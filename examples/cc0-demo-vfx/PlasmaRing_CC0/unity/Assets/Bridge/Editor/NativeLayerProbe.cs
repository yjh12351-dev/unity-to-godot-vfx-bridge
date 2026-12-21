using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;
using Object = UnityEngine.Object;
using Options = Bridge.NativeCaseCapture.Options;

namespace Bridge
{
    public static class NativeLayerProbe
    {
        public static void Run() => NativeCaseCapture.Batch(true);

        internal static ParticleSystem[] Simulate(GameObject go, int seed, int ms, bool fixedSeed = false)
        {
            var systems = go.GetComponentsInChildren<ParticleSystem>(true);
            if (systems.Length == 0) throw new InvalidOperationException("No particle systems");
            var active = new bool[systems.Length];
            var links = new int[systems.Length][];
            for (int i = 0; i < systems.Length; ++i)
            {
                var ps = systems[i];
                active[i] = ps.gameObject.activeInHierarchy;
                var children = ps.subEmitters;
                links[i] = new int[children.enabled ? children.subEmittersCount : 0];
                for (int j = 0; j < links[i].Length; ++j)
                    links[i][j] = Array.IndexOf(systems, children.GetSubEmitterSystem(j));
            }
            var top = new int[systems.Length];
            var byTransform = new Dictionary<Transform, int>();
            for (int i = 0; i < systems.Length; ++i) byTransform.Add(systems[i].transform, i);
            for (int i = 0; i < systems.Length; ++i)
            {
                top[i] = i;
                for (var tr = systems[i].transform.parent; tr; tr = tr.parent)
                    if (byTransform.TryGetValue(tr, out int ancestor) && active[ancestor]) top[i] = ancestor;
            }
            var roots = NativeProbePolicy.SimulationRoots(active, links, top);
            for (int i = 0; i < systems.Length; ++i)
            {
                if (!active[i]) continue;
                var ps = systems[i];
                ps.Stop(false, ParticleSystemStopBehavior.StopEmittingAndClear);
                if (fixedSeed || ps.useAutoRandomSeed)
                {
                    ps.useAutoRandomSeed = false;
                    ps.randomSeed = fixedSeed ? (uint)seed : (uint)seed + (uint)i;
                }
            }
            // Seed and clear every system first. Do not overwrite child particles
            // emitted by their parent with an independent, restarted clock.
            foreach (int index in roots)
                systems[index].Simulate(ms / 1000f, withChildren: true, restart: true, fixedTimeStep: true);
            return systems;
        }
        static string Hierarchy(Transform tr) => (tr.parent ? Hierarchy(tr.parent) + "/" : "") + tr.name;
        static string Cell(string text) => "\"" + (text ?? "").Replace("\"", "\"\"") + "\"";
        static string XYZ(Vector3 v) => $"{v.x:R},{v.y:R},{v.z:R}";

        // Conservative world-space envelope for framing arbitrary Shuriken systems.
        static Bounds? MeasureLayer(ParticleSystem ps, int index, int ms, StringBuilder csv, StringBuilder log)
        {
            var tr = ps.transform;
            var main = ps.main;
            var shape = ps.shape;
            var renderer = ps.GetComponent<ParticleSystemRenderer>();
            var mat = renderer ? renderer.sharedMaterial : null;
            var mesh = renderer && renderer.renderMode == ParticleSystemRenderMode.Mesh ? renderer.mesh : null;
            var meshBounds = mesh ? mesh.bounds : default;
            var space = main.simulationSpace == ParticleSystemSimulationSpace.World ? null :
                main.simulationSpace == ParticleSystemSimulationSpace.Custom ? main.customSimulationSpace : tr;
            var particles = new ParticleSystem.Particle[ps.particleCount];
            int n = particles.Length == 0 ? 0 : ps.GetParticles(particles);
            Bounds centers = default, expanded = default;
            float scale = Mathf.Max(Mathf.Abs(tr.lossyScale.x), Mathf.Abs(tr.lossyScale.y), Mathf.Abs(tr.lossyScale.z));
            for (int i = 0; i < n; ++i)
            {
                var p = particles[i];
                var pos = space ? space.TransformPoint(p.position) : p.position;
                if (i == 0) centers = expanded = new Bounds(pos, Vector3.zero);
                centers.Encapsulate(pos);
                float size = p.GetCurrentSize3D(ps).magnitude * scale;
                float radius = size * (mesh ? meshBounds.extents.magnitude + meshBounds.center.magnitude : .5f);
                if (renderer) radius += size * renderer.pivot.magnitude;
                if (renderer && renderer.renderMode == ParticleSystemRenderMode.Stretch)
                    radius += size * Mathf.Abs(renderer.lengthScale) + p.velocity.magnitude * Mathf.Abs(renderer.velocityScale);
                expanded.Encapsulate(pos - Vector3.one * radius);
                expanded.Encapsulate(pos + Vector3.one * radius);
            }
            csv.AppendLine($"{ms},{index},{Cell(Hierarchy(tr))},{n},{XYZ(centers.min)},{XYZ(centers.max)},{XYZ(expanded.min)},{XYZ(expanded.max)}");
            if (log != null)
            {
                log.AppendLine($"layer={index}\tpath={Hierarchy(tr)}\tactive={ps.gameObject.activeInHierarchy}\tseed={ps.randomSeed}" +
                    $"\tmode={renderer?.renderMode}\talign={renderer?.alignment}\tpivot={renderer?.pivot}\tsort={renderer?.sortingOrder}" +
                    $"\tmaterial={mat?.name}\tshader={mat?.shader?.name}\tmesh={mesh?.name}\tmeshCenter={meshBounds.center:R}\tmeshExtents={meshBounds.extents:R}" +
                    $"\tshape={shape.shapeType}\tshapeEnabled={shape.enabled}\tshapeMesh={shape.mesh?.name}\tradius={shape.radius}\tspace={main.simulationSpace}" +
                    $"\tlocalPosition={tr.localPosition:R}\tlocalEuler={tr.localEulerAngles:R}\tlocalScale={tr.localScale:R}\tworldPosition={tr.position:R}" +
                    $"\tduration={main.duration}\tloop={main.loop}\tmaximum={main.maxParticles}\tspeed={main.startSpeed.constantMax}\tlife={main.startLifetime.constantMax}" +
                    $"\tsize={main.startSize.constantMax}\trotation={main.startRotation.constantMax}\tgravity={main.gravityModifier.constantMax}\tsize3D={main.startSize3D}\trotation3D={main.startRotation3D}");
            }
            return n == 0 ? (Bounds?)null : expanded;
        }
        static void BuildAxes(Transform root, Options opt, List<Material> materials)
        {
            var shader = Shader.Find("Universal Render Pipeline/Unlit");
            if (!shader) throw new InvalidOperationException("Axis shader unavailable");
            void Box(Vector3 center, Vector3 size, Color color)
            {
                var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
                box.transform.SetParent(root, false);
                box.transform.localPosition = center * opt.tick;
                box.transform.localScale = size * opt.tick;
                box.GetComponent<Collider>().enabled = false;
                var material = new Material(shader);
                materials.Add(material);
                material.SetColor("_BaseColor", color);
                box.GetComponent<Renderer>().sharedMaterial = material;
            }
            void Axis(Vector3 d, Color c) => Box(d * opt.ticks * .5f, d * opt.ticks + Vector3.one * .04f, c);
            Axis(Vector3.forward, Color.red); Axis(Vector3.back, Color.blue);
            Axis(Vector3.right, Color.green); Axis(Vector3.left, Color.yellow); Axis(Vector3.up, Color.white);
            Box(Vector3.zero, Vector3.one * .35f, Color.cyan);
            for (int i = -opt.ticks; i <= opt.ticks; ++i)
                if (i != 0) Box(Vector3.forward*i, Vector3.one * (i%2 == 0 ? .22f : .12f), i > 0 ? new Color(1,.5f,0) : Color.cyan);
        }
        internal static (int count, int lit, int peak, bool requiredMissing, Bounds bounds) Measure(GameObject prefab, string dir, Options opt, bool isolate, StringBuilder log)
        {
            var csv = new StringBuilder("ms,index,path,count,min_x,min_y,min_z,max_x,max_y,max_z,ext_min_x,ext_min_y,ext_min_z,ext_max_x,ext_max_y,ext_max_z\n");
            Bounds? total = null;
            int count = 0, lit = -1, peak = 0;
            var populations = new Dictionary<int, int[]>();
            bool requiredMissing = false;
            foreach (int ms in opt.times)
            {
                var go = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
                try
                {
                    var systems = Simulate(go, opt.seed, ms);
                    count = systems.Length;
                    populations.Add(ms, systems.Select(ps => ps.particleCount).ToArray());
                    for (int j = 0; j < count; ++j)
                    {
                        var layer = MeasureLayer(systems[j], j, ms, csv, ms == opt.times[0] ? log : null);
                        if (!layer.HasValue) continue;
                        var union = total ?? layer.Value;
                        union.Encapsulate(layer.Value);
                        total = union;
                    }
                }
                finally { Object.DestroyImmediate(go); }
            }
            File.WriteAllText(Path.Combine(dir, "layer_bounds.csv"), csv.ToString());
            var bounds = total ?? new Bounds(Vector3.zero, Vector3.one);
            var center = opt.fixedCenter ? opt.center : bounds.center;
            float radius = Mathf.Max(.1f, bounds.extents.magnitude + (center-bounds.center).magnitude);
            float halfAngle = opt.fov * .5f * Mathf.Deg2Rad;
            float narrow = Mathf.Atan(Mathf.Tan(halfAngle) * Mathf.Min(1f, (float)opt.width/opt.height));
            float distance = opt.distance > 0 ? opt.distance : radius * opt.margin / Mathf.Sin(narrow);
            log.AppendLine($"center={center:R}\tradius={radius}\tdistance={distance}\toptions={JsonUtility.ToJson(opt)}");
            var axes = new GameObject("Axes");
            var materials = new List<Material>();
            try
            {
                if (opt.axes) BuildAxes(axes.transform, opt, materials);
                using var view = new Offscreen(opt.width, opt.height);
                var cam = view.Camera;
                cam.backgroundColor = opt.background;
                cam.fieldOfView = opt.fov;
                cam.nearClipPlane = Mathf.Max(.001f, (distance - radius) * .01f);
                cam.farClipPlane = distance + radius * 2 + opt.ticks * opt.tick;
                foreach (int ms in opt.times)
                {
                    var go = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
                    try
                    {
                        var systems = Simulate(go, opt.seed, ms);
                        if (!populations[ms].SequenceEqual(systems.Select(ps => ps.particleCount)))
                            throw new InvalidOperationException("Framing and capture populations differ");
                        var candidates = systems.Where(ps => ps.gameObject.activeInHierarchy && ps.particleCount > 0)
                            .Select(ps => ps.GetComponent<ParticleSystemRenderer>())
                            .Where(r => r && r.enabled && !r.forceRenderingOff).ToArray();
                        void Views(string tag)
                        {
                            int Snap(string label, Vector3 direction, Vector3 up, bool guide)
                            {
                                axes.SetActive(opt.axes && guide);
                                cam.transform.position = center + direction.normalized * distance;
                                cam.transform.LookAt(center, up);
                                string file = Path.Combine(dir, $"{label}_t{ms}ms_{tag}.png");
                                if (tag == "ALL" && label == "persp")
                                    return view.ParticleContribution(file, opt.threshold, candidates);
                                return view.Snap(file, opt.threshold);
                            }
                            int pixels = Snap("persp", opt.direction, Vector3.up, false);
                            if (tag == "ALL")
                            {
                                if (ms == 300) lit = pixels;
                                peak = Math.Max(peak, pixels);
                                if (opt.requiredVisible.Contains(ms) && pixels < NativeProbePolicy.MinimumPixels)
                                    requiredMissing = true;
                                log.AppendLine($"sample_ms={ms}\tparticle_lit={pixels}\tlive_renderers={candidates.Length}");
                            }
                            Snap("side", opt.side, Vector3.up, true);
                            Snap("top", opt.top, Vector3.forward, true);
                            axes.SetActive(false);
                        }
                        Views("ALL");
                        if (!isolate || !opt.isolate.Contains(ms)) continue;
                        var renderers = go.GetComponentsInChildren<Renderer>(true).Where(r => r.enabled).ToArray();
                        for (int j = 0; j < count; ++j)
                        {
                            if (opt.layers.Length != 0 && !opt.layers.Contains(j)) continue;
                            foreach (var r in renderers) r.enabled = r.GetComponent<ParticleSystem>() == systems[j];
                            Views("L" + j.ToString("D3"));
                        }
                    }
                    finally { Object.DestroyImmediate(go); }
                }
            }
            finally
            {
                Object.DestroyImmediate(axes);
                foreach (var material in materials) Object.DestroyImmediate(material);
            }
            return (count, lit, total.HasValue ? peak : 0, requiredMissing, bounds);
        }
    }
}
