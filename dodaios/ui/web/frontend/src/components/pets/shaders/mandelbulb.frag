// CC0 procedural fragment shader pet: Mandelbulb Orb
// Compact bounded raymarched fractal orb reacting to u_time, u_voice, and u_state.
precision mediump float;

uniform float u_time;
uniform vec2 u_resolution;
uniform float u_voice;
uniform float u_state;

varying vec2 vUv;

mat2 rot2(float a) {
  float c = cos(a);
  float s = sin(a);
  return mat2(c, -s, s, c);
}

float mandelbulbDE(vec3 pos, float power) {
  vec3 z = pos;
  float dr = 1.0;
  float r = 0.0;
  for (int i = 0; i < 5; i++) {
    r = length(z);
    if (r > 2.2) break;
    float theta = acos(clamp(z.z / max(r, 0.0001), -1.0, 1.0));
    float phi = atan(z.y, z.x);
    dr = pow(r, power - 1.0) * power * dr + 1.0;
    float zr = pow(r, power);
    theta *= power;
    phi *= power;
    z = zr * vec3(sin(theta) * cos(phi), sin(phi) * sin(theta), cos(theta)) + pos;
  }
  return 0.5 * log(max(r, 0.0001)) * r / max(dr, 0.0001);
}

vec3 palette(float state, float rim) {
  vec3 a = vec3(0.30, 0.58, 1.0);
  vec3 b = vec3(0.75, 0.42, 1.0);
  if (state > 4.5 && state < 5.5) {
    a = vec3(1.0, 0.28, 0.36);
    b = vec3(1.0, 0.65, 0.25);
  } else if (state > 3.5 && state < 4.5) {
    a = vec3(0.22, 0.88, 0.60);
    b = vec3(0.55, 1.0, 0.85);
  } else if (state > 5.5 && state < 6.5) {
    a = vec3(0.32, 0.40, 0.72);
    b = vec3(0.52, 0.62, 0.90);
  }
  return mix(a, b, clamp(rim, 0.0, 1.0));
}

void main() {
  vec2 res = max(u_resolution, vec2(1.0));
  vec2 uv = (vUv - 0.5) * 2.0;
  uv.x *= res.x / res.y;

  float voice = clamp(u_voice, 0.0, 1.0);
  float power = 6.0 + 1.5 * sin(u_time * 0.45) + voice * 1.4;

  vec3 ro = vec3(0.0, 0.0, 2.35 - voice * 0.15);
  vec3 rd = normalize(vec3(uv, -1.7));

  mat2 ry = rot2(u_time * 0.45);
  mat2 rx = rot2(sin(u_time * 0.3) * 0.35);

  float t = 0.0;
  float minDist = 10.0;
  bool hit = false;
  vec3 hitPos = vec3(0.0);

  for (int i = 0; i < 28; i++) {
    vec3 p = ro + rd * t;
    p.xz = ry * p.xz;
    p.yz = rx * p.yz;
    float d = mandelbulbDE(p, power);
    minDist = min(minDist, d);
    if (d < 0.004) {
      hit = true;
      hitPos = p;
      break;
    }
    t += max(d * 0.75, 0.01);
    if (t > 4.2) break;
  }

  float halo = exp(-minDist * 14.0) * (0.45 + voice * 0.35);
  float edgeMask = smoothstep(1.05, 0.72, length(uv));

  if (!hit) {
    float alpha = clamp(halo * edgeMask * 0.7, 0.0, 1.0);
    vec3 col = palette(u_state, 0.8) * alpha;
    gl_FragColor = vec4(col, alpha);
    return;
  }

  float e = 0.005;
  vec3 n = normalize(vec3(
    mandelbulbDE(hitPos + vec3(e, 0.0, 0.0), power) - mandelbulbDE(hitPos - vec3(e, 0.0, 0.0), power),
    mandelbulbDE(hitPos + vec3(0.0, e, 0.0), power) - mandelbulbDE(hitPos - vec3(0.0, e, 0.0), power),
    mandelbulbDE(hitPos + vec3(0.0, 0.0, e), power) - mandelbulbDE(hitPos - vec3(0.0, 0.0, e), power)
  ));

  vec3 lightDir = normalize(vec3(0.6, 0.8, 0.9));
  float diff = max(dot(n, lightDir), 0.15);
  float rim = pow(1.0 - max(dot(n, normalize(-rd)), 0.0), 2.2);
  vec3 col = palette(u_state, rim) * (diff + rim * (0.75 + voice * 0.4));
  float alpha = clamp(edgeMask, 0.0, 1.0);
  gl_FragColor = vec4(clamp(col, 0.0, 1.0) * alpha, alpha);
}
