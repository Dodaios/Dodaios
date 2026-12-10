float2 p = PositionCm.xy * .01;
float t = Seconds;
float2 fine = float2(sin(dot(p,float2(.91,1.71))+t*1.14),
                     sin(dot(p,float2(1.47,-1.92))+t*.88));
float2 swell = float2(cos(dot(p,float2(.21,.068))+t*.58),sin(dot(p,float2(.061,-.19))+t*.42));
bool tarn = PositionCm.z > 15000.;
float2 dp = (p-float2(-63.,-218.))/float2(42.,72.);
dp.x += .23*dp.y;
float angle = atan2(dp.y,dp.x);
float radius=length(dp)*(1.+.10*cos(3.*angle)+.05*sin(5.*angle));
Coverage = tarn ? step(radius,1.11) : 1.;
float depth=Texture2DSample(DepthMap,DepthMapSampler,(p+1512.)/3024.).r * 45.;
float shallows=exp(-depth*.19);
float3 glacial=lerp(float3(.012,.065,.078),float3(.055,.20,.175),shallows);
float aeration = (1.-smoothstep(.15,1.45,depth)) * smoothstep(.33,.86,sin(depth*7.-t*.81+fine.y));
MicroRoughness = .095 + .055*abs(fine.y) + .18*aeration;
SurfaceNormal = normalize(float3((.08*fine+.09*swell)*(tarn?.57:1.),1.));
return lerp(glacial, float3(.56,.65,.63), aeration*.63);
