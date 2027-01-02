// CC0 procedural fragment shader pet: Wisp Swarm
// Luminous orbital wisps reacting to u_time, u_resolution, u_voice, and u_state.
precision mediump float;

uniform float u_time;
uniform vec2 u_resolution;
uniform float u_voice;
uniform float u_state;

varying vec2 vUv;

vec3 statePalette(float state) {
  if (state > 4.5 && state < 5.5) return vec3(1.0, 0.34, 0.34);  // error
  if (state > 3.5 && state < 4.5) return vec3(0.28, 0.92, 0.62); // success
  if (state > 5.5 && state < 6.5) return vec3(0.42, 0.50, 0.85); // sleeping
  if (state > 1.5 && state < 3.5) return vec3(0.98, 0.72, 0.28); // thinking/talking
  return vec3(0.32, 0.74, 1.0);                                  // idle/listening/working
}

void main() {
  vec2 res = max(u_resolution, vec2(1.0));
  vec2 p = (vUv - 0.5) * 2.0;
  p.x *= res.x / res.y;

  float voice = clamp(u_voice, 0.0, 1.0);
  float speed = 0.85 + voice * 1.45 + (u_state > 6.5 ? 0.35 : 0.0);
  float t = u_time * speed;

  vec3 baseCol = statePalette(u_state);
  vec3 accentCol = mix(baseCol, vec3(1.0, 0.94, 0.82), 0.45);

  float glow = 0.0;
  vec3 accum = vec3(0.0);

  // Core luminous nucleus
  float coreR = length(p);
  float corePulse = 0.16 + 0.04 * sin(t * 2.1) + voice * 0.08;
  float core = exp(-coreR * coreR / max(0.015, corePulse * corePulse));
  accum += accentCol * core * 0.9;
  glow += core * 0.85;

  // Seven orbiting wisps in fixed-iteration loop
  for (int i = 0; i < 7; i++) {
    float fi = float(i);
    float angle = t * (0.75 + fi * 0.17) + fi * 0.8975979;
    float orbit = 0.36 + 0.16 * sin(t * 0.9 + fi * 1.7) + voice * 0.10;
    vec2 pos = vec2(cos(angle), sin(angle * 1.15)) * orbit;
    float d = length(p - pos);
    float wisp = 0.018 / (d * d + 0.016);
    vec3 tint = mix(baseCol, accentCol, 0.5 + 0.5 * sin(fi * 1.3 + t));
    accum += tint * wisp * 0.32;
    glow += wisp * 0.16;
  }

  // Soft circular vignette for clean transparent pet silhouette
  float mask = smoothstep(0.98, 0.52, coreR);
  float alpha = clamp(glow * mask, 0.0, 1.0);
  vec3 col = clamp(accum * mask, 0.0, 1.0);

  // Premultiplied alpha output over transparent canvas
  gl_FragColor = vec4(col * alpha, alpha);
}
