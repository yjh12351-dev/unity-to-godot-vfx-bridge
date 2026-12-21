Shader "Bridge/CC0/ParticleUnlit" {
 Properties {
  [MainTexture] _BaseMap("Particle Texture", 2D) = "white" {}
  [MainColor] _BaseColor("Particle Color", Color) = (1,1,1,1)
  _SrcBlend("Source Blend", Float) = 5
  _DstBlend("Destination Blend", Float) = 10
  _ZWrite("Z Write", Float) = 0
 }
 SubShader {
  Tags { "Queue"="Transparent" "RenderType"="Transparent" "RenderPipeline"="UniversalPipeline" }
  Pass {
   Tags { "LightMode"="SRPDefaultUnlit" }
   Blend [_SrcBlend] [_DstBlend]
   ZWrite [_ZWrite]
   Cull Off
   HLSLPROGRAM
   #pragma vertex Vert
   #pragma fragment Frag
   #pragma target 3.0
   #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
   TEXTURE2D(_BaseMap); SAMPLER(sampler_BaseMap);
   CBUFFER_START(UnityPerMaterial)
   float4 _BaseMap_ST;
   float4 _BaseColor;
   CBUFFER_END
   struct Attributes { float4 positionOS:POSITION; float4 color:COLOR; float2 uv:TEXCOORD0; };
   struct Varyings { float4 positionCS:SV_POSITION; float4 color:COLOR; float2 uv:TEXCOORD0; };
   Varyings Vert(Attributes input) {
    Varyings output;
    output.positionCS = TransformObjectToHClip(input.positionOS.xyz);
    output.color = input.color * _BaseColor;
    output.uv = input.uv * _BaseMap_ST.xy + _BaseMap_ST.zw;
    return output;
   }
   half4 Frag(Varyings input):SV_Target {
    return SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, input.uv) * input.color;
   }
   ENDHLSL
  }
 }
}
