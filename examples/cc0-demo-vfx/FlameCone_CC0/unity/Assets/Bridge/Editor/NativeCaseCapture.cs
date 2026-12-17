// Multi-prefab diagnostics. All paths and optional reference hashes are supplied at runtime.
using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace Bridge
{
    public static class NativeCaseCapture
    {
        [Serializable] internal class Options
        {
            public int width = 900, height = 600, seed = 101, threshold = 30;
            public int[] times = NativeCapture.Samples;
            public int[] isolate = { 100, 300, 600 };
            public int[] layers = Array.Empty<int>();
            public int[] requiredVisible = Array.Empty<int>();
            public Vector3 direction = new Vector3(1,1,-3);
            public Vector3 side = new Vector3(1,.25f,0);
            public Vector3 top = Vector3.up;
            public Vector3 center;
            public bool fixedCenter, axes = true;
            public float distance, fov = 48, margin = 1.15f, tick = 1;
            public int ticks = 8;
            public Color background = Color.black;
            public string[] hashes = Array.Empty<string>();
        }
        public static void Run() => Batch(false);
        internal static void Batch(bool isolate)
        {
            CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
            string root = Environment.GetEnvironmentVariable(isolate ? "NATIVE_PROBE_DIR" : "NATIVE_CASES_DIR");
            var paths = (Environment.GetEnvironmentVariable("NATIVE_CASES") ??
                         Environment.GetEnvironmentVariable("NATIVE_PREFAB_PATH") ?? "")
                .Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
            if (string.IsNullOrEmpty(root) || paths.Length == 0)
                throw new ArgumentException("Supply NATIVE_CASES and the probe output directory");
            var options = new Options();
            string config = Environment.GetEnvironmentVariable("NATIVE_OPTIONS");
            if (!string.IsNullOrEmpty(config)) JsonUtility.FromJsonOverwrite(File.ReadAllText(config), options);
            string expected = Environment.GetEnvironmentVariable("NATIVE_EXPECTED_SHA256");
            if (!string.IsNullOrEmpty(expected)) options.hashes = new[] { expected };
            string direction = Environment.GetEnvironmentVariable("NATIVE_CAM_DIR");
            if (!string.IsNullOrEmpty(direction))
            {
                var xyz = direction.Split(',').Select(v => float.Parse(v, CultureInfo.InvariantCulture)).ToArray();
                if (xyz.Length != 3 || xyz.Any(x => float.IsNaN(x) || float.IsInfinity(x)))
                    throw new ArgumentException("NATIVE_CAM_DIR expects three finite numbers");
                options.direction = new Vector3(xyz[0], xyz[1], xyz[2]);
            }
            if (Vector3.Cross(options.direction, Vector3.up).sqrMagnitude < 1e-8f ||
                options.seed < 1 || options.width < 1 || options.height < 1 || options.times.Length == 0
                || options.times.Any(t => t < 0) || options.fov <= 0 || options.fov >= 180 || options.margin < 1
                || options.tick <= 0 || options.threshold < 0 || options.threshold > 255
                || options.requiredVisible == null || options.requiredVisible.Any(t => !options.times.Contains(t))
                || (options.hashes.Length != 0 && options.hashes.Length != paths.Length))
                throw new ArgumentException("Invalid probe options");
            if (Directory.Exists(root) && Directory.EnumerateFileSystemEntries(root).Any())
                throw new IOException("Use a new output directory for each probe batch");
            if (options.background.maxColorComponent != 0 || options.times.Distinct().Count() != options.times.Length)
                throw new ArgumentException("Visibility checks require black background and unique sample times");
            Directory.CreateDirectory(root);
            NativeSetupURP.Prepare();
            bool failed = false;
            var summary = new StringBuilder("case\tstatus\tlayers\tinvalid_materials\tmissing_dependencies\tlit_300ms\tpeak_lit\tmin\tmax\n");
            for (int i = 0; i < paths.Length; ++i)
            {
                string id = "case_" + i.ToString("D3");
                string dir = Path.Combine(root, id);
                Directory.CreateDirectory(dir);
                try
                {
                    var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(paths[i]);
                    if (!prefab) throw new FileNotFoundException("Prefab unavailable", paths[i]);
                    string hash;
                    using (var sha = SHA256.Create())
                    using (var stream = File.OpenRead(paths[i]))
                        hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    if (options.hashes.Length > 0 && !hash.Equals(options.hashes[i], StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("Unexpected prefab digest");
                    var log = new StringBuilder();
                    log.AppendLine($"prefab\t{paths[i]}\tsha256\t{hash}");
                    log.AppendLine($"unity\t{Application.unityVersion}\tgpu\t{SystemInfo.graphicsDeviceName}\tapi\t{SystemInfo.graphicsDeviceType}\tpipeline\t{GraphicsSettings.currentRenderPipeline.name}\tcolorSpace\t{QualitySettings.activeColorSpace}");
                    log.AppendLine($"urp_version\t{NativeSetupURP.UrpVersion}");
                    var deps = AssetDatabase.GetDependencies(paths[i], true);
                    int missing = 0;
                    foreach (string dep in deps)
                        if (!File.Exists(dep) && !AssetDatabase.LoadMainAssetAtPath(dep))
                        {
                            log.AppendLine("missing_dependency\t" + dep);
                            ++missing;
                        }
                    log.AppendLine($"dependencies\t{deps.Length}\tmissing\t{missing}");
                    int invalid = Materials(prefab, log);
                    var result = NativeLayerProbe.Measure(prefab, dir, options, isolate, log);
                    invalid = Math.Max(invalid, Materials(prefab, log));
                    string status = NativeProbePolicy.Status(invalid, missing, result.peak, result.requiredMissing);
                    failed |= status != "OK";
                    File.WriteAllText(Path.Combine(dir, "case_info.txt"), log.ToString());
                    File.WriteAllText(Path.Combine(dir, "status.txt"), status);
                    summary.AppendLine($"{id}\t{status}\t{result.count}\t{invalid}\t{missing}\t{result.lit}\t{result.peak}\t{result.bounds.min:R}\t{result.bounds.max:R}");
                }
                catch (Exception ex)
                {
                    Debug.LogException(ex);
                    failed = true;
                    File.WriteAllText(Path.Combine(dir, "status.txt"), "FAILED");
                    summary.AppendLine(id + "\tFAILED");
                }
            }
            File.WriteAllText(Path.Combine(root, "_cases_summary.tsv"), summary.ToString());
            File.WriteAllText(Path.Combine(root, "_probe_done.txt"), failed ? "FAILED" : "OK");
            if (failed) throw new InvalidOperationException("One or more prefab probes failed");
        }
        static int Materials(GameObject prefab, StringBuilder log)
        {
            int invalid = 0;
            foreach (var mat in prefab.GetComponentsInChildren<Renderer>(true).SelectMany(r => r.sharedMaterials).Distinct())
            {
                var shader = mat ? mat.shader : null;
                int errors = NativeSetupURP.ShaderErrors(shader, out int messages);
                if (errors > 0) ++invalid;
                log.AppendLine($"material\t{mat?.name}\tshader\t{shader?.name}\tsupported\t{shader?.isSupported}\terrors\t{errors}\tmessages\t{messages}\tpasses\t{shader?.passCount}");
            }
            return invalid;
        }
    }
}
