// Scan projection in world metres keeps texel density consistent on cliffs and near the road cuts.
float3 p = PositionCm * 0.01;
float3 geometric = cross(ddx(p), ddy(p));
geometric *= (geometric.z < 0. ? -1. : 1.) * rsqrt(max(dot(geometric, geometric), 1e-12));
float3 n = normalize(lerp(Parameters.TangentToWorld[2], geometric, .06));
float3 tri = pow(abs(n), 6.0);
tri /= max(tri.x + tri.y + tri.z, 0.0001);
float2 uvX = p.yz / 5.2;
float2 uvY = p.xz / 5.2;
float2 uvZ = p.xy / 5.2;

#define FJORD_TRIPLANAR(T, S) (Texture2DSample(T, S, uvX) * tri.x + Texture2DSample(T, S, uvY) * tri.y + Texture2DSample(T, S, uvZ) * tri.z)
float3 rock = FJORD_TRIPLANAR(RockBase, RockBaseSampler).rgb;
float rockR = FJORD_TRIPLANAR(RockRoughness, RockRoughnessSampler).r;
float2 nx = Texture2DSample(RockNormal, RockNormalSampler, uvX).rg * 2.0 - 1.0;
float2 ny = Texture2DSample(RockNormal, RockNormalSampler, uvY).rg * 2.0 - 1.0;
float2 nz = Texture2DSample(RockNormal, RockNormalSampler, uvZ).rg * 2.0 - 1.0;
float3 grooves = tri.x * float3(0,nx.x,nx.y) + tri.y * float3(ny.x,0,ny.y) + tri.z * float3(nz,0);
#undef FJORD_TRIPLANAR

float2 snowUV = mul(float2x2(0.82, -0.57, 0.57, 0.82), p.xy / 3.4);
float2 shoreUV = p.xy / 3.0;
float3 snow = Texture2DSample(SnowBase, SnowBaseSampler, snowUV).rgb;
float3 shore = Texture2DSample(ShoreBase, ShoreBaseSampler, shoreUV).rgb;
float snowR = Texture2DSample(SnowRoughness, SnowRoughnessSampler, snowUV).r;
float shoreR = Texture2DSample(ShoreRoughness, ShoreRoughnessSampler, shoreUV).r;
float2 snowN = Texture2DSample(SnowNormal, SnowNormalSampler, snowUV).rg * 2.0 - 1.0;
float2 shoreN = Texture2DSample(ShoreNormal, ShoreNormalSampler, shoreUV).rg * 2.0 - 1.0;
float breakup = Texture2DSample(RockBase, RockBaseSampler, p.xy / 68. + p.z / 90.).g;
float accumulation = smoothstep(0.40, 0.85, n.z + n.y * 0.14 + (breakup - .27) * .4);
float snowline = smoothstep(56., 227., p.z + 75. * breakup - 32. * n.x);
float cover = saturate(accumulation * (snowline + smoothstep(.83, 1., n.z) * .18));
float beach = (1. - smoothstep(4., 23., p.z)) * smoothstep(.46, .83, n.z);
float wet = 1. - smoothstep(0.35, 2.5, p.z);
float3 albedo = lerp(rock * float3(.82,.88,.92), shore, beach);
albedo *= lerp(1., .39, wet);
MicroRoughness = lerp(lerp(lerp(rockR, shoreR, beach), .24, wet), max(.50, snowR), cover);
float3 detail = lerp(lerp(grooves, float3(shoreN,0), beach), float3(snowN,0), cover);
SurfaceNormal = normalize(n + (detail - n * dot(detail,n)) * .39);
return lerp(albedo, clamp(snow, .15, .81), cover);
