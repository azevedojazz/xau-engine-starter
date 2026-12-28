// Ambient dark-mode ribbon gradient rendered in OKLab with static 1px grain.

const VERTEX_SOURCE = `
attribute vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}
`;

const FRAGMENT_SOURCE = `
precision highp float;

uniform vec2 u_res;
uniform float u_dpr;
uniform float u_time;

const float PI = 3.14159265359;
const float PERIOD = 27.0;

float srgbToLinear(float c) {
  return c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4);
}

float linearToSrgb(float c) {
  c = clamp(c, 0.0, 1.0);
  return c <= 0.0031308 ? 12.92 * c : 1.055 * pow(c, 1.0 / 2.4) - 0.055;
}

vec3 rgbToOklab(vec3 srgb) {
  float r = srgbToLinear(srgb.r);
  float g = srgbToLinear(srgb.g);
  float b = srgbToLinear(srgb.b);

  float l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b;
  float m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b;
  float s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b;

  float l_ = pow(max(l, 0.0), 1.0 / 3.0);
  float m_ = pow(max(m, 0.0), 1.0 / 3.0);
  float s_ = pow(max(s, 0.0), 1.0 / 3.0);

  return vec3(
    0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
    1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
    0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
  );
}

vec3 oklabToSrgb(vec3 lab) {
  float l_ = lab.x + 0.3963377774 * lab.y + 0.2158037573 * lab.z;
  float m_ = lab.x - 0.1055613458 * lab.y - 0.0638541728 * lab.z;
  float s_ = lab.x - 0.0894841775 * lab.y - 1.2914855480 * lab.z;

  float l = l_ * l_ * l_;
  float m = m_ * m_ * m_;
  float s = s_ * s_ * s_;

  float r =  4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
  float g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
  float b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s;

  return vec3(linearToSrgb(r), linearToSrgb(g), linearToSrgb(b));
}

// Non-sinusoidal static 2D hash (Dave Hoskins) to avoid stripes and flicker.
float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

vec3 paletteOklab(float t) {
  vec3 c0 = rgbToOklab(vec3(0.01961, 0.03137, 0.09020)); // #050817
  vec3 c1 = rgbToOklab(vec3(0.04314, 0.12157, 0.52549)); // #0B1F86
  vec3 c2 = rgbToOklab(vec3(0.12157, 0.29412, 1.00000)); // #1F4BFF
  vec3 c3 = rgbToOklab(vec3(0.55294, 0.69020, 1.00000)); // #8DB0FF
  vec3 c4 = rgbToOklab(vec3(0.92941, 0.94902, 1.00000)); // #EDF2FF
  vec3 c5 = c0;                                          // #050817

  t = clamp(t, 0.0, 1.0);
  if (t < 0.20) return mix(c0, c1, smoothstep(0.0, 0.20, t));
  if (t < 0.44) return mix(c1, c2, smoothstep(0.20, 0.44, t));
  if (t < 0.66) return mix(c2, c3, smoothstep(0.44, 0.66, t));
  if (t < 0.80) return mix(c3, c4, smoothstep(0.66, 0.80, t));
  return mix(c4, c5, smoothstep(0.80, 1.0, t));
}

void main() {
  vec2 uv = gl_FragCoord.xy / u_res;
  float phase = u_time * (2.0 * PI / PERIOD);

  // Ribbon sits softly across the viewport with a subtle diagonal sweep.
  float bigWave = 0.09 * sin(uv.x * 2.0 * PI * 0.85 - phase);
  float smallWave = 0.032 * sin(uv.x * 2.0 * PI * 1.9 + phase * 1.65 + 1.1);
  float center = 0.48 + 0.07 * (uv.x - 0.5) + bigWave + smallWave;

  // Doubled band width (~80% of screen height) with subtle organic thickness variation.
  float halfHeight = 0.40 + 0.044 * cos(uv.x * 2.0 * PI * 1.1 - phase * 0.8 + 0.5);
  float signedDist = (uv.y - center) / halfHeight;

  // Shape scalar: 0 at top edge, 1 at bottom edge, clamped smoothly into background.
  float inBand = 1.0 - smoothstep(0.72, 1.08, abs(signedDist));
  float t = clamp(0.5 - 0.5 * signedDist, 0.0, 1.0);

  // Static ~1px triangular grain shifts which palette stop each pixel samples.
  float cell = max(1.0, floor(u_dpr));
  vec2 px = floor(gl_FragCoord.xy / cell);
  float tri = hash12(px + 13.7) + hash12(px + 91.3) - 1.0;

  float grainAmp = mix(0.008, 0.072, inBand);
  float tGrain = clamp(t + tri * grainAmp, 0.0, 1.0);

  vec3 bg = rgbToOklab(vec3(0.01961, 0.03137, 0.09020));
  vec3 bandColor = paletteOklab(tGrain);
  float fade = smoothstep(0.0, 1.0, inBand);
  vec3 lab = mix(bg, bandColor, fade * 0.94);

  // Faint anti-banding dither strictly in the dark background.
  vec3 srgb = oklabToSrgb(lab) + vec3(tri * (1.0 / 255.0) * (1.0 - fade));
  gl_FragColor = vec4(clamp(srgb, 0.0, 1.0), 1.0);
}
`;

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    gl.deleteShader(shader);
    return null;
  }
  return shader;
}

function initGradient() {
  const canvas = document.getElementById("bgCanvas");
  if (!canvas) return;
  const gl = canvas.getContext("webgl", {
    alpha: false,
    antialias: false,
    depth: false,
    stencil: false,
    powerPreference: "low-power",
  });
  if (!gl) return;

  let program = null;
  let uRes = null;
  let uDpr = null;
  let uTime = null;
  let dpr = 1;
  let rafId = 0;
  let startMs = performance.now();
  let visible = true;
  let contextLost = false;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  function setupProgram() {
    const vs = compile(gl, gl.VERTEX_SHADER, VERTEX_SOURCE);
    const fs = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SOURCE);
    if (!vs || !fs) return false;
    program = gl.createProgram();
    if (!program) return false;
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      program = null;
      return false;
    }
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, "a_pos");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.useProgram(program);
    uRes = gl.getUniformLocation(program, "u_res");
    uDpr = gl.getUniformLocation(program, "u_dpr");
    uTime = gl.getUniformLocation(program, "u_time");
    return true;
  }

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.round(window.innerWidth * dpr));
    const height = Math.max(1, Math.round(window.innerHeight * dpr));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    if (!contextLost) gl.viewport(0, 0, width, height);
  }

  function draw(seconds) {
    if (contextLost || !program) return;
    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform1f(uDpr, dpr);
    gl.uniform1f(uTime, seconds);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function stop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  function shouldAnimate() {
    return (
      !contextLost &&
      program !== null &&
      document.documentElement.dataset.theme === "dark" &&
      !document.hidden &&
      visible &&
      !reduced.matches
    );
  }

  function renderFrame(nowMs) {
    rafId = 0;
    draw((nowMs - startMs) / 1000);
    if (shouldAnimate()) rafId = requestAnimationFrame(renderFrame);
  }

  function sync() {
    stop();
    if (contextLost || !program || document.documentElement.dataset.theme !== "dark") return;
    resize();
    if (reduced.matches) {
      draw(2.2);
      return;
    }
    draw((performance.now() - startMs) / 1000);
    if (shouldAnimate()) rafId = requestAnimationFrame(renderFrame);
  }

  if (!setupProgram()) return;
  resize();

  window.addEventListener("resize", () => {
    resize();
    if (document.documentElement.dataset.theme === "dark") {
      draw(reduced.matches ? 2.2 : (performance.now() - startMs) / 1000);
    }
  }, { passive: true });
  document.addEventListener("visibilitychange", sync);
  reduced.addEventListener("change", sync);
  new MutationObserver(sync).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(entries => {
      visible = entries.some(entry => entry.isIntersecting);
      sync();
    }).observe(canvas);
  }
  canvas.addEventListener("webglcontextlost", event => {
    event.preventDefault();
    contextLost = true;
    stop();
  });
  canvas.addEventListener("webglcontextrestored", () => {
    contextLost = false;
    startMs = performance.now();
    if (setupProgram()) sync();
  });

  sync();
}

initGradient();
