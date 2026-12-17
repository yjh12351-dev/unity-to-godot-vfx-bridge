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
    public static class NativeCapture
    {
        internal static readonly int[] Samples = { 100, 300, 600, 1000, 1600, 2800, 5000 };
        internal const string Prefab = "Assets/Bridge/Effect.prefab";
        static Vector3 Vector(float[] a) => NativePlayback.Reflect(new Vector3(a[0], a[1], a[2]));
        internal static void Aim(Camera camera, NativePlayback.View view)
        {
            camera.transform.position = Vector(view.position_m);
            camera.transform.LookAt(Vector(view.target_m), Vector(view.up));
            camera.orthographic = true;
            camera.orthographicSize = view.ortho_height_m / 2;
        }

        [MenuItem("Bridge/Instantiate preview and camera")]
        static void Preview()
        {
            NativeSetupURP.Configure();
            var go = (GameObject)PrefabUtility.InstantiatePrefab(AssetDatabase.LoadAssetAtPath<GameObject>(Prefab));
            var playback = go.GetComponent<NativePlayback>();
            var view = playback ? JsonUtility.FromJson<NativePlayback.Recipe>(playback.births.text).camera
                                : NativeShurikenCapture.CanonicalCamera;
            var camera = Camera.main;
            if (!camera) camera = new GameObject("Preview").AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = Color.black;
            camera.allowHDR = camera.allowMSAA = false;
            Aim(camera, view);
        }

        static string Box(Bounds? bounds)
        {
            if (!bounds.HasValue) return "null";
            var a = bounds.Value.min; var b = bounds.Value.max;
            return "[" + string.Join(",", new[] { a.x,a.y,a.z,b.x,b.y,b.z }
                .Select(x => x.ToString("R", CultureInfo.InvariantCulture))) + "]";
        }
        static string Frame(NativePlayback player, int ms)
        {
            // Layer IDs are validated ASCII identifiers in the source recipe.
            string layers = string.Join(",", player.Layers.Select(x => $"\"{x.Key}\":{Box(x.Value)}"));
            return $"{{\"ms\":{ms},\"count\":{player.Count},\"draw_calls\":{player.DrawCalls}," +
                   $"\"aabb\":{Box(player.Total)},\"layers\":{{{layers}}}}}";
        }
        public static void Run()
        {
            string root = Environment.GetEnvironmentVariable("BRIDGE_OUTPUT");
            if (string.IsNullOrEmpty(root)) throw new ArgumentException("Set BRIDGE_OUTPUT");
            if (Directory.Exists(root) && Directory.EnumerateFileSystemEntries(root).Any())
                throw new IOException("Use a new output directory for each capture");
            Directory.CreateDirectory(root);
            int selfCheck = NativeSetupURP.Prepare();
            var asset = AssetDatabase.LoadAssetAtPath<GameObject>(Prefab);
            var go = (GameObject)PrefabUtility.InstantiatePrefab(asset);
            var player = go.GetComponent<NativePlayback>();
            try
            {
                int errors = NativeSetupURP.ShaderErrors(player.lightShader, out _);
                if (errors > 0) throw new InvalidOperationException("Invalid light shader");
                var data = JsonUtility.FromJson<NativePlayback.Recipe>(player.births.text);
                var frames = new List<string>();
                using (var view = new Offscreen(data.camera.pixels, data.camera.pixels))
                {
                    Aim(view.Camera, data.camera);
                    player.Initialize(view.Camera);
                    foreach (int ms in Samples)
                    {
                        if (ms > data.window_s * 1000) throw new ArgumentException("Invalid sample window");
                        player.Seek(ms / 1000.0);
                        int lit = view.Snap(Path.Combine(root, ms + ".png"));
                        if (player.Executions != 1 || player.DrawCalls != player.Count)
                            throw new InvalidOperationException("Incomplete URP light pass");
                        Debug.Log($"Sample {ms} ms, lit pixels={lit}");
                        errors = Math.Max(errors, NativeSetupURP.ShaderErrors(player.lightShader, out _));
                        frames.Add(Frame(player, ms));
                    }
                }
                string json = $"{{\"engine\":\"unity\",\"version\":\"{Application.unityVersion}\"," +
                    $"\"urp_version\":\"{NativeSetupURP.UrpVersion}\",\"backend\":\"{SystemInfo.graphicsDeviceType}\",\"seed\":{data.seed}," +
                    $"\"camera\":{JsonUtility.ToJson(data.camera)},\"window_s\":" +
                    data.window_s.ToString("R", CultureInfo.InvariantCulture) +
                    $",\"self_check_lit\":{selfCheck},\"shader_errors\":{errors},\"frames\":[" + string.Join(",", frames) + "]}";
                File.WriteAllText(Path.Combine(root, "capture.json"), json);
                if (errors != 0) throw new InvalidOperationException("Light shader compilation failed");
            }
            finally { player.Release(); Object.DestroyImmediate(go); }
        }
    }
}
