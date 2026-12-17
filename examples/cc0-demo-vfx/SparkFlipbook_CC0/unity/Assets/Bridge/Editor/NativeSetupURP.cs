using System;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object = UnityEngine.Object;

namespace Bridge
{
    public static class NativeSetupURP
    {
        internal static string UrpVersion { get; private set; }
        const string Settings = "Assets/BridgeSettings";
        const string Pipeline = Settings + "/Pipeline.asset";

        [InitializeOnLoadMethod]
        static void OnLoad()
        {
            if (Application.isBatchMode) return;
            EditorApplication.delayCall += () => {
                if (File.Exists("Assets/Bridge/Effect.prefab") && !GraphicsSettings.currentRenderPipeline)
                    Configure();
            };
        }

        [MenuItem("Bridge/Configure URP 14")]
        public static void Configure()
        {
            var package = UnityEditor.PackageManager.PackageInfo.FindForAssembly(typeof(UniversalRenderPipelineAsset).Assembly);
            if (package == null || !System.Text.RegularExpressions.Regex.IsMatch(package.version ?? "",
                    @"\A14\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-t[1-9][0-9]*)?\z") || !Application.unityVersion.StartsWith("2022.3."))
                throw new InvalidOperationException("Unity 2022.3 with URP 14.x required");
            UrpVersion = package.version;
            if (!AssetDatabase.IsValidFolder(Settings)) AssetDatabase.CreateFolder("Assets", "BridgeSettings");
            var pipeline = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>(Pipeline);
            if (!pipeline)
            {
                string path = Settings + "/Renderer.asset";
                var renderer = AssetDatabase.LoadAssetAtPath<UniversalRendererData>(path);
                if (!renderer)
                {
                    renderer = ScriptableObject.CreateInstance<UniversalRendererData>();
                    ResourceReloader.ReloadAllNullIn(renderer, "Packages/com.unity.render-pipelines.universal");
                    AssetDatabase.CreateAsset(renderer, path);
                }
                pipeline = ScriptableObject.CreateInstance<UniversalRenderPipelineAsset>();
                var serialized = new SerializedObject(pipeline);
                var list = serialized.FindProperty("m_RendererDataList");
                list.arraySize = 1;
                list.GetArrayElementAtIndex(0).objectReferenceValue = renderer;
                serialized.ApplyModifiedPropertiesWithoutUndo();
                AssetDatabase.CreateAsset(pipeline, Pipeline);
            }
            pipeline.supportsHDR = true;
            pipeline.msaaSampleCount = 1;
            pipeline.renderScale = 1;
            PlayerSettings.colorSpace = ColorSpace.Linear;
            GraphicsSettings.defaultRenderPipeline = pipeline;
            int current = QualitySettings.GetQualityLevel();
            for (int i = 0; i < QualitySettings.names.Length; ++i)
            {
                QualitySettings.SetQualityLevel(i, false);
                QualitySettings.renderPipeline = pipeline;
            }
            QualitySettings.SetQualityLevel(current, false);
            EditorUtility.SetDirty(pipeline);
            AssetDatabase.SaveAssets();
            if (GraphicsSettings.currentRenderPipeline != pipeline)
                throw new InvalidOperationException("URP activation failed");
        }

        internal static int Prepare()
        {
            if (!Application.isBatchMode || SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
                throw new InvalidOperationException("Use -batchmode with a graphics device");
            Configure();
            if (QualitySettings.activeColorSpace != ColorSpace.Linear)
                throw new InvalidOperationException("Reopen the project in linear color space");
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            ShaderUtil.allowAsyncCompilation = false;
            return SelfCheck();
        }

        internal static int ShaderErrors(Shader shader, out int messages)
        {
            messages = 0;
            if (!shader) return 1;
            int errors = 0;
            foreach (var msg in ShaderUtil.GetShaderMessages(shader))
            {
                ++messages;
                if (msg.severity.ToString() != "Error") continue;
                ++errors;
                Debug.LogError(msg.message);
            }
            if (!shader.isSupported || shader.passCount == 0 || shader.name == "Hidden/InternalErrorShader"
                || ShaderUtil.ShaderHasError(shader)) errors = Math.Max(1, errors);
            return errors;
        }

        public static void Run() => Prepare();

        static int SelfCheck()
        {
            var shader = Shader.Find("Universal Render Pipeline/Unlit");
            if (ShaderErrors(shader, out _) != 0) throw new InvalidOperationException("URP Unlit unavailable");
            var emitter = new GameObject("SelfCheck");
            var mat = new Material(shader);
            try
            {
                var ps = emitter.AddComponent<ParticleSystem>();
                ps.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
                ps.useAutoRandomSeed = false;
                ps.randomSeed = 7u;
                var main = ps.main;
                main.startSpeed = 0f;
                main.startSize = .5f;
                main.startLifetime = 2f;
                var emission = ps.emission;
                emission.rateOverTime = 64f;
                var shape = ps.shape;
                shape.shapeType = ParticleSystemShapeType.Sphere;
                shape.radius = .75f;
                emitter.GetComponent<ParticleSystemRenderer>().sharedMaterial = mat;
                ps.Simulate(.5f, false, true, true);
                using (var view = new Offscreen(128, 128))
                {
                    view.Camera.transform.position = Vector3.back * 4;
                    int lit = view.Snap(Environment.GetEnvironmentVariable("NATIVE_SELFCHECK_PNG"), 32);
                    if (ps.particleCount == 0 || lit < 50 || ShaderErrors(shader, out _) != 0)
                        throw new InvalidOperationException("URP self-check failed");
                    var message = $"URP self-check passed, lit pixels={lit}, backend={SystemInfo.graphicsDeviceType}, urp_version={UrpVersion}";
                    Debug.Log(message);
                    var file = Environment.GetEnvironmentVariable("NATIVE_MARKER");
                    if (!string.IsNullOrEmpty(file)) File.WriteAllText(file, message);
                    return lit;
                }
            }
            finally { Object.DestroyImmediate(emitter); Object.DestroyImmediate(mat); }
        }
    }

    internal sealed class Offscreen : IDisposable
    {
        public readonly Camera Camera;
        readonly RenderTexture target;
        readonly Texture2D pixels;
        public Offscreen(int width, int height)
        {
            target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            if (!target.Create() || !target.sRGB) throw new InvalidOperationException("sRGB target unavailable");
            pixels = new Texture2D(width, height, TextureFormat.RGB24, false, false);
            Camera = new GameObject("Capture").AddComponent<Camera>();
            Camera.enabled = false;
            Camera.clearFlags = CameraClearFlags.SolidColor;
            Camera.backgroundColor = Color.black;
            Camera.allowMSAA = Camera.allowHDR = false;
            Camera.targetTexture = target;
            Camera.aspect = (float)width / height;
            Camera.GetUniversalAdditionalCameraData().renderPostProcessing = false;
        }
        public int Snap(string path, int threshold = 0)
        {
            var previous = RenderTexture.active;
            try
            {
                Camera.Render();
                RenderTexture.active = target;
                pixels.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                pixels.Apply();
                if (!string.IsNullOrEmpty(path)) File.WriteAllBytes(path, pixels.EncodeToPNG());
                int lit = 0;
                foreach (var c in pixels.GetPixels32())
                    if (c.r > threshold || c.g > threshold || c.b > threshold) ++lit;
                return lit;
            }
            finally { RenderTexture.active = previous; }
        }
        // Require light added by live particle renderers in this exact view and sample.
        // Subtract the same scene without live renderers; static scenery alone is insufficient.
        public int ParticleContribution(string path, int threshold, ParticleSystemRenderer[] live)
        {
            Snap(path, threshold);
            if (live.Length == 0) return 0;
            var shown = pixels.GetPixels32();
            try
            {
                foreach (var renderer in live) renderer.enabled = false;
                Snap(null, threshold);
            }
            finally
            {
                foreach (var renderer in live) renderer.enabled = true;
            }
            var hidden = pixels.GetPixels32();
            int count = 0;
            for (int i = 0; i < shown.Length; ++i)
            {
                var c = shown[i];
                var b = hidden[i];
                if (!NativeProbePolicy.Contributes(c.r, c.g, c.b, b.r, b.g, b.b, threshold)) continue;
                if (c.r >= 200 && c.b >= 200 && c.g <= 45)
                    throw new InvalidOperationException("Check possible error material in particle capture");
                ++count;
            }
            return count;
        }
        public void Dispose()
        {
            Camera.targetTexture = null;
            Object.DestroyImmediate(Camera.gameObject);
            Object.DestroyImmediate(pixels);
            target.Release();
            Object.DestroyImmediate(target);
        }
    }
}
