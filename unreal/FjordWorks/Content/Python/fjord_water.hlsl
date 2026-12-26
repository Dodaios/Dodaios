// Seamless Norwegian fjord ocean and glacial tarn shader (zero out-of-bounds depth wrap).
float2 p = PositionCm.xy * .01;
float t = Seconds;
bool tarn = PositionCm.z > 15000.;
float2 dp = (p - float2(-63., -218.)) / float2(42., 72.);
float angle = atan2(dp.y, dp.x);
dp.x += .23 * dp.y;
float radius = length(dp) * (1. + .10 * cos(3. * angle) + .05 * sin(5. * angle));
Coverage = tarn ? step(radius, 1.07) : 1.;

// Clamp bathymetry lookup strictly inside the 3024 m terrain bounds; open sea beyond is deep.
float2 bUV = (p + 1512.) / 3024.;
float inBounds = step(0.003, bUV.x) * step(bUV.x, 0.997) * step(0.003, bUV.y) * step(bUV.y, 0.997);
float depth = lerp(45.0, Texture2DSample(DepthMap, DepthMapSampler, saturate(bUV)).r * 45.0, inBounds);
float shallows = exp(-depth * .19) * inBounds;

float2 wind = float2(.94, .341);
float2 across = float2(-wind.y, wind.x);
float u = dot(p, wind), v = dot(p, across);
float shelter = .60 + .20 * sin(v * .031 + sin(u * .014)) + .14 * cos(u * .019 - v * .011);
float swell = cos(u * .16 + .55 * sin(v * .082) - t * .42);
float chop = cos(u * .71 + v * .26 + .92 * sin(u * .053 + v * .11) - t * .82);
float ripple = cos(u * 2.5 - v * .58 + 1.3 * sin(u * .12 + v * .071) - t * 1.45);
float detail = 1. - smoothstep(.16, 1.8, max(length(ddx(p)), length(ddy(p))));
float2 slope = wind * (.038 * swell + .036 * chop + .028 * ripple * detail) + across * (.012 * chop - .010 * ripple * detail);
SurfaceNormal = normalize(float3(slope * shelter * (tarn ? .45 : 1.), 1.));

float foam = inBounds * (1. - smoothstep(.18, 1.35, depth)) * smoothstep(.52, .90, chop + swell * .28);
MicroRoughness = lerp(.14 + .12 * shelter, .65, foam);
float3 deep = tarn ? float3(.036, .14, .17) : float3(.018, .072, .112);
float3 water = lerp(deep, float3(.07, .26, .25), shallows);
return lerp(water, float3(.72, .78, .79), foam * .58);
