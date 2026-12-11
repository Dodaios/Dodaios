// Dark sci-fi war-industry basalt, scorched iron-ore and high-altitude ash shader.
// World-metre triplanar projection keeps cliff strata crisp across the 16x16 km continent.
float3 p = PositionCm * 0.01;
float3 geometric = cross(ddx(p), ddy(p));
geometric *= (geometric.z < 0. ? -1. : 1.) * rsqrt(max(dot(geometric, geometric), 1e-12));
float3 n = normalize(lerp(Parameters.TangentToWorld[2], geometric, .08));
float3 tri = pow(abs(n), 6.0);
tri /= max(tri.x + tri.y + tri.z, 0.0001);

float3 bend = float3(
    sin(p.y * .018 + p.z * .015) + .43 * sin(p.x * .011 - p.y * .027),
    sin(p.z * .024 + p.x * .014) + .39 * sin(p.y * .009 + p.x * .031),
    sin(p.x * .019 - p.y * .016) + .51 * sin(p.z * .029 + p.x * .012));
float3 mapped = p + bend * 6.5;
float2 uvX = mapped.yz / 14.0;
float2 uvY = mapped.xz / 14.0;
float2 uvZ = mapped.xy / 14.0;

#define FJORD_TRIPLANAR(T, S) (Texture2DSample(T, S, uvX) * tri.x + Texture2DSample(T, S, uvY) * tri.y + Texture2DSample(T, S, uvZ) * tri.z)
float3 rock = FJORD_TRIPLANAR(RockBase, RockBaseSampler).rgb;
float rockR = FJORD_TRIPLANAR(RockRoughness, RockRoughnessSampler).r;
float2 nx = Texture2DSample(RockNormal, RockNormalSampler, uvX).rg * 2.0 - 1.0;
float2 ny = Texture2DSample(RockNormal, RockNormalSampler, uvY).rg * 2.0 - 1.0;
float2 nz = Texture2DSample(RockNormal, RockNormalSampler, uvZ).rg * 2.0 - 1.0;
float3 grooves = tri.x * float3(0, nx.x, nx.y) + tri.y * float3(ny.x, 0, ny.y) + tri.z * float3(nz, 0);
#undef FJORD_TRIPLANAR

float2 ashUV = mul(float2x2(0.82, -0.57, 0.57, 0.82), mapped.xy / 7.5);
float2 shoreUV = mapped.xy / 9.0;
float3 snow = Texture2DSample(SnowBase, SnowBaseSampler, ashUV).rgb;
float3 shore = Texture2DSample(ShoreBase, ShoreBaseSampler, shoreUV).rgb;
float snowR = Texture2DSample(SnowRoughness, SnowRoughnessSampler, ashUV).r;
float shoreR = Texture2DSample(ShoreRoughness, ShoreRoughnessSampler, shoreUV).r;
float2 snowN = Texture2DSample(SnowNormal, SnowNormalSampler, ashUV).rg * 2.0 - 1.0;
float2 shoreN = Texture2DSample(ShoreNormal, ShoreNormalSampler, shoreUV).rg * 2.0 - 1.0;

float macro = Texture2DSample(RockBase, RockBaseSampler, p.xy / 210. + p.z / 160.).g;
float mid = Texture2DSample(RockBase, RockBaseSampler, p.xy / 48. - p.z / 75.).r;

// Dark volcanic basalt cliffs + iron-slag industrial flats + high-ridge soot/frost
float3 luma = float3(.2126, .7152, .0722);
float rockL = saturate(dot(rock, luma));
float3 basalt = float3(.36, .39, .43) * (.032 + .18 * rockL);
float3 ironOre = float3(.48, .31, .21) * (.045 + .20 * rockL);

float flatMask = smoothstep(.62, .92, n.z);
float oreBand = flatMask * smoothstep(35., 460., p.z) * (1. - smoothstep(520., 680., p.z)) * smoothstep(.28, .72, mid);
float3 substrate = lerp(basalt, ironOre, oreBand * .58);

// Soot-dusted frost only on the highest windswept ridges (> 560 m)
float highRidge = smoothstep(540., 760., p.z + 90. * (macro - .4));
float cover = saturate(highRidge * smoothstep(.54, .88, n.z + (macro - .3) * .35) * .62);
float3 ashFrost = clamp(.28 + .16 * dot(snow, luma), .22, .46) * float3(.78, .82, .86);

// Oil-dark wet industrial coastal basalt & slag gravel
float beach = (1. - smoothstep(4., 34., p.z)) * smoothstep(.42, .84, n.z);
float wet = 1. - smoothstep(0.5, 4.5, p.z);
float3 slagGravel = lerp(dot(shore, luma).xxx, shore, .28) * .32;

float3 albedo = lerp(substrate, slagGravel, beach);
albedo *= lerp(1., .42, wet);

MicroRoughness = lerp(lerp(lerp(max(.58, rockR), max(.64, shoreR), beach), .22, wet), max(.72, snowR), cover);
float footprint = max(length(ddx(p)), length(ddy(p)));
float attenuate = 1. - smoothstep(.35, 3.2, footprint);
float3 rockDetail = lerp(grooves, float3(shoreN, 0), beach) * .34;
float3 detail = lerp(rockDetail, float3(snowN, 0) * .09, cover) * attenuate;
SurfaceNormal = normalize(n + detail - n * dot(detail, n));
return lerp(albedo, ashFrost, cover);
