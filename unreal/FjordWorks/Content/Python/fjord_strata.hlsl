// Multi-scale triplanar Norwegian Lofoten gneiss, alpine moss-tundra and wind-sculpted snow.
float3 p = PositionCm * 0.01;
float3 geometric = cross(ddx(p), ddy(p));
geometric *= (geometric.z < 0. ? -1. : 1.) * rsqrt(max(dot(geometric, geometric), 1e-12));
float3 n = normalize(lerp(Parameters.TangentToWorld[2], geometric, .12));
float3 tri = pow(abs(n), 6.0);
tri /= max(tri.x + tri.y + tri.z, 0.0001);

float3 bend = float3(
    sin(p.y * .038 + p.z * .021) + .43 * sin(p.x * .027 - p.y * .068),
    sin(p.z * .053 + p.x * .031) + .39 * sin(p.y * .018 + p.x * .082),
    sin(p.x * .044 - p.y * .034) + .51 * sin(p.z * .065 + p.x * .025));
float3 mapped = p + bend * 4.2;

// Dual-scale triplanar rock eliminates smooth plastic look at both 800 m overview and close-up.
float2 uvX = mapped.yz / 9.2;
float2 uvY = mapped.xz / 9.2;
float2 uvZ = mapped.xy / 9.2;
float2 mX = mapped.yz / 29.0;
float2 mY = mapped.xz / 29.0;
float2 mZ = mapped.xy / 29.0;

#define FJORD_TRI(T, S, X, Y, Z) (Texture2DSample(T, S, X) * tri.x + Texture2DSample(T, S, Y) * tri.y + Texture2DSample(T, S, Z) * tri.z)
float3 rockMid = FJORD_TRI(RockBase, RockBaseSampler, uvX, uvY, uvZ).rgb;
float3 rockMacro = FJORD_TRI(RockBase, RockBaseSampler, mX, mY, mZ).rgb;
float3 rock = lerp(rockMid, rockMacro, .38);
float rockR = FJORD_TRI(RockRoughness, RockRoughnessSampler, uvX, uvY, uvZ).r;
float2 nx = Texture2DSample(RockNormal, RockNormalSampler, uvX).rg * 2.0 - 1.0;
float2 ny = Texture2DSample(RockNormal, RockNormalSampler, uvY).rg * 2.0 - 1.0;
float2 nz = Texture2DSample(RockNormal, RockNormalSampler, uvZ).rg * 2.0 - 1.0;
float3 grooves = tri.x * float3(0, nx.x, nx.y) + tri.y * float3(ny.x, 0, ny.y) + tri.z * float3(nz, 0);
#undef FJORD_TRI

float2 snowUV = mul(float2x2(0.82, -0.57, 0.57, 0.82), mapped.xy / 4.4);
float2 shoreUV = mapped.xy / 5.8;
float3 snow = Texture2DSample(SnowBase, SnowBaseSampler, snowUV).rgb;
float3 shore = Texture2DSample(ShoreBase, ShoreBaseSampler, shoreUV).rgb;
float snowR = Texture2DSample(SnowRoughness, SnowRoughnessSampler, snowUV).r;
float shoreR = Texture2DSample(ShoreRoughness, ShoreRoughnessSampler, shoreUV).r;
float2 snowN = Texture2DSample(SnowNormal, SnowNormalSampler, snowUV).rg * 2.0 - 1.0;
float2 shoreN = Texture2DSample(ShoreNormal, ShoreNormalSampler, shoreUV).rg * 2.0 - 1.0;

float breakup = Texture2DSample(RockBase, RockBaseSampler, p.xy / 72. + p.z / 85.).g;
float fineBreak = Texture2DSample(RockBase, RockBaseSampler, p.xy / 21. - p.z / 30.).r;
float wind = sin(p.x * .018 + p.y * .007 + bend.y * .28);

// Steep granite ribs (slope > ~30 deg) stay exposed as fractured dark Norwegian gneiss.
float snowShelf = smoothstep(.60, .89, n.z + n.y * .08 + (breakup - .34) * .42 + .04 * wind);
float snowline = smoothstep(55., 235., p.z + 82. * (breakup - .25) - 38. * n.x);
float cover = saturate(snowShelf * (snowline + smoothstep(.88, 1., n.z) * .10));

// Nordic alpine moss, heather and lichen carpet in lower sheltered valleys (10 m .. 190 m).
float valleyMask = smoothstep(7., 28., p.z) * (1. - smoothstep(135., 230., p.z + 45. * breakup));
float tundra = saturate(valleyMask * smoothstep(.56, .84, n.z + (fineBreak - .45) * .25) * (1. - cover * .85));

float beach = (1. - smoothstep(3., 20., p.z)) * smoothstep(.46, .84, n.z);
float wet = 1. - smoothstep(0.4, 2.8, p.z);

float3 luma = float3(.2126, .7152, .0722);
float rockL = saturate(dot(rock, luma));
// Rich dark-slate Lofoten gneiss with subtle mineral veins
float3 gneiss = float3(.48, .54, .60) * (.042 + .34 * rockL) * (0.85 + 0.30 * fineBreak);
// Deep Nordic moss & heather tundra palette
float3 moss = lerp(float3(.11, .16, .085), float3(.21, .18, .10), fineBreak) * (0.72 + 0.50 * rockL);
float3 shingle = lerp(dot(shore, luma).xxx, shore, .46) * .78;

float snowL = saturate(dot(snow, luma));
float snowAlbedo = clamp(.66 + .16 * (snowL - .36) + .045 * (breakup - .25) + .02 * wind, .58, .85);
float3 firn = snowAlbedo * float3(.93, .97, 1.0);

float3 albedo = lerp(gneiss, moss, tundra);
albedo = lerp(albedo, shingle, beach);
albedo *= lerp(1., .46, wet);

MicroRoughness = lerp(lerp(lerp(lerp(rockR, .86, tundra), shoreR, beach), .22, wet), clamp(snowR * .78, .44, .74), cover);
float footprint = max(length(ddx(p)), length(ddy(p)));
float attenuate = 1. - smoothstep(.22, 2.2, footprint);
float3 rockDetail = lerp(grooves, float3(shoreN, 0), beach) * .38;
float3 detail = lerp(rockDetail, float3(snowN, 0) * .11, cover) * attenuate;
SurfaceNormal = normalize(n + detail - n * dot(detail, n));
return lerp(albedo, firn, cover);
