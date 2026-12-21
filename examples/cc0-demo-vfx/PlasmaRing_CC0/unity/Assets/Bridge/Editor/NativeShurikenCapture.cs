using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Bridge
{
    public static class NativeShurikenCapture
    {
        const int Seed = 5237;
        internal static readonly NativePlayback.View CanonicalCamera = new NativePlayback.View
        {
            position_m = new[] { 0f, 0f, 6f }, target_m = new[] { 0f, 0f, 0f }, up = new[] { 0f, 1f, 0f },
            ortho_height_m = 4f, pixels = 512
        };

        static long SourceId(ParticleSystem system)
        {
            var source = PrefabUtility.GetCorrespondingObjectFromSource(system);
            if (!source || AssetDatabase.GetAssetPath(source) != NativeCapture.Prefab ||
                !AssetDatabase.TryGetGUIDAndLocalFileIdentifier(source, out string _, out long id))
                throw new InvalidOperationException("Unmapped ParticleSystem");
            return id;
        }

        static void CheckShaders(ParticleSystemRenderer renderer)
        {
            if (!renderer || !renderer.sharedMaterial) throw new InvalidOperationException("Missing particle material");
            foreach (var mat in renderer.sharedMaterials)
                if (!mat || NativeSetupURP.ShaderErrors(mat.shader, out _) != 0)
                    throw new InvalidOperationException("Invalid particle shader");
        }

        static string Frame(GameObject go, int ms, long[] ids, Offscreen view, string path)
        {
            var systems = NativeLayerProbe.Simulate(go, Seed, ms, fixedSeed: true).ToDictionary(SourceId);
            if (systems.Count != ids.Length) throw new InvalidOperationException("Unexpected ParticleSystem count");
            var live = new List<ParticleSystemRenderer>();
            var counts = new List<string>();
            var layers = new List<string>();
            var total = new NativeProbePolicy.Centers();
            int count = 0;
            for (int i = 0; i < ids.Length; ++i)
            {
                var ps = systems[ids[i]];
                var renderer = ps.GetComponent<ParticleSystemRenderer>();
                CheckShaders(renderer);
                int n = ps.particleCount;
                string key = "\"layer_" + i + "\":";
                counts.Add(key + n);
                if (n == 0) continue;
                if (!ps.gameObject.activeInHierarchy || !renderer.enabled || renderer.forceRenderingOff ||
                    renderer.renderMode == ParticleSystemRenderMode.None)
                    throw new InvalidOperationException("Disabled live renderer");
                live.Add(renderer);
                var particles = new ParticleSystem.Particle[n];
                if (ps.GetParticles(particles) != n) throw new InvalidOperationException("Incomplete particle readback");
                var main = ps.main;
                Transform space = null;
                if (main.simulationSpace == ParticleSystemSimulationSpace.Local) space = ps.transform;
                if (main.simulationSpace == ParticleSystemSimulationSpace.Custom)
                {
                    space = main.customSimulationSpace;
                    if (!space) throw new InvalidOperationException("Missing simulation space");
                }
                var layer = new NativeProbePolicy.Centers();
                foreach (var p in particles)
                {
                    var world = space ? space.TransformPoint(p.position) : p.position;
                    layer.Add(world.x, world.y, world.z);
                    total.Add(world.x, world.y, world.z);
                }
                layers.Add(key + layer.Json());
                count += n;
            }
            int lit = view.ParticleContribution(path, 3, live.ToArray());
            foreach (var renderer in live) CheckShaders(renderer);
            Debug.Log($"Shuriken {ms} ms, live particles={count}, lit pixels={lit}, active renderers={live.Count}, " +
                      "counts={" + string.Join(",", counts) + "}");
            if (count > 0 && lit < NativeProbePolicy.MinimumPixels)
                throw new InvalidOperationException("Insufficient visible particle contribution");
            return $"{{\"ms\":{ms},\"count\":{count},\"active_renderers\":{live.Count},\"aabb\":{total.Json()}," +
                "\"counts\":{" + string.Join(",", counts) + "},\"layers\":{" + string.Join(",", layers) + "}}";
        }

        public static void Run()
        {
            CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
            string root = Environment.GetEnvironmentVariable("BRIDGE_OUTPUT");
            if (string.IsNullOrEmpty(root)) throw new ArgumentException("Set BRIDGE_OUTPUT");
            if (Directory.Exists(root) && Directory.EnumerateFileSystemEntries(root).Any())
                throw new IOException("Use a new output directory for each capture");
            double window = double.Parse(Environment.GetEnvironmentVariable("BRIDGE_WINDOW_S") ?? "5.1",
                                         NumberStyles.Float, CultureInfo.InvariantCulture);
            if (double.IsNaN(window) || double.IsInfinity(window) || NativeCapture.Samples.Any(ms => ms > window * 1000))
                throw new ArgumentException("Invalid sample window");
            Directory.CreateDirectory(root);
            int selfCheck = NativeSetupURP.Prepare();
            long[] ids = NativeProbePolicy.SystemIds(File.ReadAllText(NativeCapture.Prefab));
            var asset = AssetDatabase.LoadAssetAtPath<GameObject>(NativeCapture.Prefab);
            if (!asset) throw new FileNotFoundException("Shuriken prefab unavailable", NativeCapture.Prefab);
            var frames = new List<string>();
            using (var view = new Offscreen(CanonicalCamera.pixels, CanonicalCamera.pixels))
            {
                NativeCapture.Aim(view.Camera, CanonicalCamera);
                foreach (int ms in NativeCapture.Samples)
                {
                    var go = (GameObject)PrefabUtility.InstantiatePrefab(asset);
                    try { frames.Add(Frame(go, ms, ids, view, Path.Combine(root, ms + ".png"))); }
                    finally { Object.DestroyImmediate(go); }
                }
            }
            string json = "{\"engine\":\"unity\",\"profile\":\"unity_shuriken\",\"bounds_method\":\"particle_centers\"," +
                $"\"version\":\"{Application.unityVersion}\",\"urp_version\":\"{NativeSetupURP.UrpVersion}\"," +
                $"\"backend\":\"{SystemInfo.graphicsDeviceType}\",\"seed\":{Seed},\"camera\":{JsonUtility.ToJson(CanonicalCamera)}," +
                $"\"window_s\":{window:R},\"self_check_lit\":{selfCheck},\"shader_errors\":0,\"frames\":[" + string.Join(",", frames) + "]}";
            File.WriteAllText(Path.Combine(root, "capture.json"), json);
        }
    }
}
