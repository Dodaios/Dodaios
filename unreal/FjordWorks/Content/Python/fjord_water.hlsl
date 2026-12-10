// Shoreline coverage follows the same unskewed polar angle as the elevation source.
float2 p = PositionCm.xy * .01;
float t = Seconds;
bool tarn = PositionCm.z > 15000.;
float2 dp = (p-float2(-63.,-218.))/float2(42.,72.);
float angle = atan2(dp.y,dp.x);
dp.x += .23*dp.y;
float radius = length(dp)*(1.+.10*cos(3.*angle)+.05*sin(5.*angle));
Coverage = tarn ? step(radius,1.07) : 1.;

float depth = Texture2DSample(DepthMap,DepthMapSampler,(p+1512.)/3024.).r * 45.;
float shallows = exp(-depth*.17);
// Long swells and fine wind ripples travel in the same prevailing direction.
// Phase modulation prevents the intersecting waves from forming a lattice.
float2 wind = float2(.94,.341);
float2 across = float2(-wind.y,wind.x);
float u = dot(p,wind), v = dot(p,across);
float shelter = .62 + .18*sin(v*.036 + sin(u*.017)) + .15*cos(u*.023-v*.011);
float swell = cos(u*.19 + .51*sin(v*.093) - t*.46);
float chop = cos(u*.78 + v*.23 + .95*sin(u*.057+v*.12) - t*.86);
float ripple = cos(u*2.7-v*.62+1.35*sin(u*.13+v*.074)-t*1.52);
float detail = 1. - smoothstep(.14,1.2,max(length(ddx(p)),length(ddy(p))));
float2 slope = wind*(.042*swell+.041*chop+.032*ripple*detail) + across*(.013*chop-.011*ripple*detail);
SurfaceNormal = normalize(float3(slope*shelter*(tarn?.50:1.),1.));
float foam = (1.-smoothstep(.15,1.2,depth)) * smoothstep(.54,.91,chop+swell*.26);
MicroRoughness = lerp(.19 + .12 * shelter, .67, foam);
float3 deep = tarn ? float3(.045,.15,.17) : float3(.026,.10,.135);
float3 water = lerp(deep, float3(.10,.29,.26), shallows);
return lerp(water,float3(.62,.67,.64),foam*.55);
