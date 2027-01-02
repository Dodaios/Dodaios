// CC0 procedural fragment shader pet: Mirror Fold
// Kaleidoscopic folded crystalline prism reacting to u_time, u_voice, and u_state.
precision mediump float;

uniform float u_time;
uniform vec2 u_resolution;
uniform float u_voice;
uniform float u_state;

varying vec2 vUv;

mat2 rot(float a) {
  float c = cos(a);
  float s = sin(a);
  return mat2(c, -s, s, c);
}

vec3 hueColor(float state, float phase) {
  vec3 c1 = vec3(0.24, 0.84, 0.96);
  vec3 c2 = vec3(0.95, 0.45, 0.82);
  if (state > 4.5 && state < 5.5) {
    c1 = vec3(1.0, 0.30, 0.30);
    c2 = vec3(1.0, 0.72, 0.35);
  } else if (state > 3.5 && state < 4.5) {
    c1 = vec3(0.20, 0.92, 0.58);
    c2 = vec3(0.62, 0.98, 0.86);
  } else if (state > 1.5 && state < 3.5) {
    c1 = vec3(0.98, 0.78, 0.24);
    c2 = vec3(0.96, 0.48, 0.28);
  }
  return mix(c1, c2, 0.5 + 0.5 * sin(phase));
}

void main() {
  vec2 res = max(u_resolution, vec2(1.0));
  vec2 p = (vUv - 0.5) * 2.0;
  p.x *= res.x / res.y;

  float radial = length(p);
  float voice = clamp(u_voice, 0.0, 1.0);
  float t = u_time * (0.65 + voice * 1.1);

  vec2 q = p;
  float accum = 0.0;
  vec3 col = vec3(0.0);

  for (int i = 0; i < 5; i++) {
    float fi = float(i);
    q = abs(q) - (0.28 + 0.06 * sin(t + fi) + voice * 0.08);
    q = rot(0.62 + t * 0.22 + fi * 0.25) * q;
    float edge = abs(length(q) - 0.22);
    float facet = 0.022 / (edge + 0.018);
    col += hueColor(u_state, t * 0.8 + fi * 1.15 + radial * 2.5) * facet * 0.28;
    accum += facet * 0.22;
  }

  float shape = smoothstep(0.92, 0.42, radial);
  float alpha = clamp(accum * shape, 0.0, 1.0);
  col = clamp(col * shape, 0.0, 1.0);

  gl_FragColor = vec4(col * alpha, alpha);
}
