// Runtime component shared by all axial additive recipes. Times are absolute seconds.
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

namespace Bridge
{
    public sealed class NativePlayback : MonoBehaviour
    {
        [Serializable] public class View
        {
            public float[] position_m, target_m, up;
            public float ortho_height_m;
            public int pixels;
        }
        [Serializable] public class Key { public float t, v; }
        [Serializable] public class Birth
        {
            public string layer, pattern;
            public double start, life;
            public float[] position, velocity, gravity, pivot, color;
            public float width, height, angle, spin, phase;
            public Key[] size, opacity;
        }
        [Serializable] public class Recipe
        {
            public int seed;
            public double window_s;
            public View camera;
            public Birth[] particles;
        }
        public TextAsset births;
        public Shader lightShader;
        public Recipe Data { get; private set; }
        public readonly Dictionary<string, Bounds> Layers = new Dictionary<string, Bounds>();
        public Bounds? Total { get; private set; }
        public int Count { get; private set; }
        public int DrawCalls { get; private set; }
        public int Executions { get; private set; }
        static readonly string[] Patterns = { "flame", "halo", "ember", "star", "ring", "orbit", "sigil", "spark" };
        static readonly int Tint = Shader.PropertyToID("_Tint"), Pattern = Shader.PropertyToID("_Pattern"),
            Age = Shader.PropertyToID("_Age"), Phase = Shader.PropertyToID("_Phase"), Seconds = Shader.PropertyToID("_Seconds");
        Mesh quad;
        Material material;
        Matrix4x4[] poses;
        MaterialPropertyBlock[] properties;
        Camera onlyCamera;
        LightPass pass;
        double epoch;

        // Submit after transparent geometry and before URP resolves the camera target.
        // Count the draw commands we actually submit for this camera (excludes pipeline work).
        sealed class LightPass : ScriptableRenderPass
        {
            readonly NativePlayback player;
            public LightPass(NativePlayback player)
            {
                this.player = player;
                renderPassEvent = RenderPassEvent.AfterRenderingTransparents;
            }
            public override void Execute(ScriptableRenderContext context, ref RenderingData renderingData)
            {
                var cmd = CommandBufferPool.Get("Bridge light");
                try
                {
                    int submitted = 0;
                    for (int i = 0; i < player.Count; ++i)
                    {
                        cmd.DrawMesh(player.quad, player.poses[i], player.material, 0, 0, player.properties[i]);
                        ++submitted;
                    }
                    context.ExecuteCommandBuffer(cmd);
                    player.DrawCalls = submitted;
                    ++player.Executions;
                }
                finally { CommandBufferPool.Release(cmd); }
            }
        }

        public void Initialize(Camera target = null)
        {
            onlyCamera = target;
            if (pass != null) return;
            if (!births || !lightShader || lightShader.name != "Bridge/Light")
                throw new InvalidOperationException("Missing birth data or Bridge/Light shader");
            Data = JsonUtility.FromJson<Recipe>(births.text);
            poses = new Matrix4x4[Data.particles.Length];
            properties = new MaterialPropertyBlock[poses.Length];
            quad = new Mesh { name = "Light quad", hideFlags = HideFlags.HideAndDontSave };
            quad.vertices = new[] { new Vector3(-.5f,-.5f,0), new Vector3(.5f,-.5f,0),
                                    new Vector3(.5f,.5f,0), new Vector3(-.5f,.5f,0) };
            quad.uv = new[] { Vector2.zero, Vector2.right, Vector2.one, Vector2.up };
            quad.triangles = new[] { 0,2,1, 0,3,2 };
            material = new Material(lightShader) { hideFlags = HideFlags.HideAndDontSave };
            pass = new LightPass(this);
            RenderPipelineManager.beginCameraRendering += Enqueue;
        }
        void Enqueue(ScriptableRenderContext context, Camera camera)
        {
            if (onlyCamera ? camera != onlyCamera : camera.cameraType != CameraType.Game) return;
            camera.GetUniversalAdditionalCameraData().scriptableRenderer.EnqueuePass(pass);
        }
        void OnEnable()
        {
            if (!Application.isPlaying) return;
            Initialize();
            epoch = Time.timeAsDouble;
        }
        void LateUpdate() => Seek(Time.timeAsDouble - epoch);
        public void Release()
        {
            RenderPipelineManager.beginCameraRendering -= Enqueue;
            pass = null;
            if (Application.isPlaying) { Destroy(quad); Destroy(material); }
            else { DestroyImmediate(quad); DestroyImmediate(material); }
            quad = null;
            material = null;
        }
        void OnDisable() => Release();

        static float Evaluate(Key[] keys, float u)
        {
            for (int j = 1; j < keys.Length; ++j)
            {
                var a = keys[j-1]; var b = keys[j];
                if (u <= b.t) return Mathf.Lerp(a.v, b.v, (u-a.t)/(b.t-a.t));
            }
            return keys[keys.Length-1].v;
        }
        static Vector3 V(float[] v) => new Vector3(v[0], v[1], v[2]);
        public static Vector3 Reflect(Vector3 v) => new Vector3(v.x, v.y, -v.z);
        public void Seek(double seconds)
        {
            Count = DrawCalls = Executions = 0;
            Total = null;
            Layers.Clear();
            foreach (var p in Data.particles)
            {
                double elapsed = seconds - p.start;
                if (elapsed < 0 || elapsed >= p.life) continue;
                float dt = (float)elapsed, u = (float)(elapsed / p.life);
                float size = Evaluate(p.size, u), width = size*p.width, height = size*p.height;
                var rotation = Quaternion.AngleAxis((p.angle + dt*p.spin)*Mathf.Rad2Deg, Vector3.forward);
                var center = V(p.position) + V(p.velocity)*dt + .5f*V(p.gravity)*dt*dt
                    + rotation * new Vector3(width*p.pivot[0], height*p.pivot[1], p.pivot[2]);
                var pose = transform.localToWorldMatrix * Matrix4x4.TRS(Reflect(center), rotation, new Vector3(width,height,1));
                poses[Count] = pose;
                if (!Layers.TryGetValue(p.layer, out var bounds))
                    bounds = new Bounds(Reflect(pose.MultiplyPoint3x4(Vector3.zero)), Vector3.zero);
                for (int x = -1; x <= 1; x += 2)
                    for (int y = -1; y <= 1; y += 2)
                        bounds.Encapsulate(Reflect(pose.MultiplyPoint3x4(new Vector3(.5f*x,.5f*y,0))));
                Layers[p.layer] = bounds;
                int pattern = Array.IndexOf(Patterns, p.pattern);
                if (pattern < 0) throw new InvalidOperationException("Unknown light pattern");
                var block = properties[Count] ?? (properties[Count] = new MaterialPropertyBlock());
                block.SetVector(Tint, new Vector4(p.color[0], p.color[1], p.color[2], Evaluate(p.opacity, u)));
                block.SetFloat(Pattern, pattern);
                block.SetFloat(Age, u);
                block.SetFloat(Phase, p.phase);
                block.SetFloat(Seconds, (float)seconds);
                ++Count;
            }
            foreach (var bounds in Layers.Values)
            {
                var total = Total ?? bounds;
                total.Encapsulate(bounds);
                Total = total;
            }
        }
    }
}
