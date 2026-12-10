// Scan projection in world metres keeps texel density consistent on cliffs and near the road cuts.
float3 p = PositionCm * 0.01;
float3 geometric = cross(ddx(p), ddy(p));
geometric *= (geometric.z < 0. ? -1. : 1.) * rsqrt(max(dot(geometric, geometric), 1e-12));
float3 n = normalize(lerp(Parameters.TangentToWorld[2], geometric, .06));
float3 tri = pow(abs(n), 6.0);
tri /= max(tri.x + tri.y + tri.z, 0.0001);
// The same low-frequency coordinate field bends diffuse, normal and roughness
// together. This keeps fractures continuous across a cliff without a grid of
// repeated reference patches on the valley's horizontal benches.
float3 bend = float3(
    sin(p.y * .041 + p.z * .022) + .43 * sin(p.x * .029 - p.y * .071),
    sin(p.z * .057 + p.x * .033) + .39 * sin(p.y * .019 + p.x * .086),
    sin(p.x * .047 - p.y * .036) + .51 * sin(p.z * .069 + p.x * .027));
float3 mapped = p + bend * 3.8;
float2 uvX = mapped.yz / 8.7;
float2 uvY = mapped.xz / 8.7;
float2 uvZ = mapped.xy / 8.7;

#define FJORD_TRIPLANAR(T, S) (Texture2DSample(T, S, uvX) * tri.x + Texture2DSample(T, S, uvY) * tri.y + Texture2DSample(T, S, uvZ) * tri.z)
float3 rock = FJORD_TRIPLANAR(RockBase, RockBaseSampler).rgb;
float rockR = FJORD_TRIPLANAR(RockRoughness, RockRoughnessSampler).r;
float2 nx = Texture2DSample(RockNormal, RockNormalSampler, uvX).rg * 2.0 - 1.0;
float2 ny = Texture2DSample(RockNormal, RockNormalSampler, uvY).rg * 2.0 - 1.0;
float2 nz = Texture2DSample(RockNormal, RockNormalSampler, uvZ).rg * 2.0 - 1.0;
float3 grooves = tri.x * float3(0,nx.x,nx.y) + tri.y * float3(ny.x,0,ny.y) + tri.z * float3(nz,0);
#undef FJORD_TRIPLANAR

float2 snowUV = mul(float2x2(0.82, -0.57, 0.57, 0.82), mapped.xy / 3.9);
float2 shoreUV = mapped.xy / 5.3;
float3 snow = Texture2DSample(SnowBase, SnowBaseSampler, snowUV).rgb;
float3 shore = Texture2DSample(ShoreBase, ShoreBaseSampler, shoreUV).rgb;
float snowR = Texture2DSample(SnowRoughness, SnowRoughnessSampler, snowUV).r;
float shoreR = Texture2DSample(ShoreRoughness, ShoreRoughnessSampler, shoreUV).r;
float2 snowN = Texture2DSample(SnowNormal, SnowNormalSampler, snowUV).rg * 2.0 - 1.0;
float2 shoreN = Texture2DSample(ShoreNormal, ShoreNormalSampler, shoreUV).rg * 2.0 - 1.0;
float breakup = Texture2DSample(RockBase, RockBaseSampler, p.xy / 68. + p.z / 90.).g;
float wind = sin(p.x * .017 + p.y * .006 + bend.y * .25);
float accumulation = smoothstep(.47, .83, n.z + n.y * .11 + (breakup - .27) * .5 + .045 * wind);
float snowline = smoothstep(32., 220., p.z + 75. * breakup - 32. * n.x);
float cover = saturate(accumulation * (snowline + smoothstep(.83, 1., n.z) * .13));
float beach = (1. - smoothstep(4., 23., p.z)) * smoothstep(.46, .83, n.z);
float wet = 1. - smoothstep(0.35, 2.5, p.z);

// Use the measured fracture and roughness from the warm rock scan as local
// relief on a dark gneiss substrate. Snow albedo has much lower contrast
// than the dirty source patch; broad wind-polished drifts carry its shape.
float3 luma = float3(.2126, .7152, .0722);
float rockL = saturate(dot(rock, luma));
float3 gneiss = float3(.69,.78,.85) * (.050 + .32 * rockL);
float snowL = saturate(dot(snow, luma));
float snowAlbedo = clamp(.64 + .14 * (snowL - .36) + .045 * (breakup - .25) + .018 * wind, .57, .81);
float3 firn = snowAlbedo * float3(.965,.99,1.);
float3 shingle = lerp(dot(shore,luma).xxx, shore, .42);
float3 albedo = lerp(gneiss, shingle, beach);
albedo *= lerp(1., .48, wet);
MicroRoughness = lerp(lerp(lerp(rockR, shoreR, beach), .25, wet), max(.62, snowR), cover);
float footprint = max(length(ddx(p)), length(ddy(p)));
float attenuate = 1. - smoothstep(.20, 1.6, footprint);
float3 rockDetail = lerp(grooves, float3(shoreN,0), beach) * .29;
float3 detail = lerp(rockDetail, float3(snowN,0) * .075, cover) * attenuate;
SurfaceNormal = normalize(n + detail - n * dot(detail,n));
return lerp(albedo, firn, cover);
