/*!
 * 博客文章朗读（单文件）
 *
 * 基于 chotu-tts-rs / chotu-tts-web@0.1.2（MITNC-1.0）
 * https://github.com/tyrchen/chotu-tts-rs
 * 以及 anytts-zh（代码 Apache-2.0；BZNSYP 预训练权重仅限非商业科研）
 * https://github.com/rgrluo/anytts-zh
 *
 * - 只在博客文章页（.md-content--post）注入入口，不影响首页、归档等列表页
 * - 点击后才按需加载所选语音引擎与模型，文本不离开浏览器
 * - 样式、UI、内联 Worker、分句、预取、播放控制全部在本文件内
 */
(function () {
  "use strict";

  if (window.__jiegeBlogTtsLoaded) return;
  window.__jiegeBlogTtsLoaded = true;

  // 两条独立的加载路径：主路径走 jsDelivr + 作者的 GitHub Pages，
  // 备用路径走 esm.sh / unpkg / raw.githubusercontent / Hugging Face。
  var CHOTU_CONFIGS = [
    {
      module: "https://cdn.jsdelivr.net/npm/chotu-tts-web@0.1.2/+esm",
      wasmJs: "https://cdn.jsdelivr.net/npm/chotu-tts-web@0.1.2/wasm/chotu_tts_core.js",
      wasm: "https://cdn.jsdelivr.net/npm/chotu-tts-web@0.1.2/wasm/chotu_tts_core_bg.wasm",
      assetBase: "https://tyrchen.github.io/chotu-tts-rs",
      modelUrl: "https://tyrchen.github.io/chotu-tts-rs/models/chotu_v0_3_stream_i8.ctts"
    },
    {
      module: "https://esm.sh/chotu-tts-web@0.1.2",
      wasmJs: "https://unpkg.com/chotu-tts-web@0.1.2/wasm/chotu_tts_core.js",
      wasm: "https://unpkg.com/chotu-tts-web@0.1.2/wasm/chotu_tts_core_bg.wasm",
      assetBase: "https://raw.githubusercontent.com/tyrchen/chotu-tts-rs/d502c6c0d6377abe56708bc917fe22a3c55992d8/demo",
      modelUrl: "https://huggingface.co/mlpupil/chotu-v03-bilingual-ckpt/resolve/main/wasm/chotu_v0_3_stream_i8.ctts"
    }
  ];

  var VOICES = [
    { id: "zf_wenjing", name: "文静", label: "文静 · 中英女声", group: "中文 / 中英混读" },
    { id: "zm_zheyuan", name: "哲远", label: "哲远 · 中英男声", group: "中文 / 中英混读" },
    { id: "af_heart", name: "Heart", label: "Heart · 美式女声", group: "English" },
    { id: "am_adam", name: "Adam", label: "Adam · 美式男声", group: "English" },
    { id: "af_bella", name: "Bella", label: "Bella · 美式女声", group: "English" },
    { id: "af_nicole", name: "Nicole", label: "Nicole · 美式女声", group: "English" },
    { id: "am_fenrir", name: "Fenrir", label: "Fenrir · 美式男声", group: "English" },
    { id: "am_michael", name: "Michael", label: "Michael · 美式男声", group: "English" },
    { id: "bf_emma", name: "Emma", label: "Emma · 英式女声", group: "English" },
    { id: "bm_lewis", name: "Lewis", label: "Lewis · 英式男声", group: "English" }
  ];

  var ANYTTS_VOICES = [
    { id: "default", name: "中文女声", label: "默认 · 中文女声", group: "中文" }
  ];

  var ANYTTS_SEED = 1;
  var ANYTTS_COMMIT = "16fd95be89c43e46c39c7f7bde03df9f520314bf";

  function anyttsWasmUrls(file) {
    return [
      "https://cdn.jsdelivr.net/gh/rgrluo/anytts-zh@" + ANYTTS_COMMIT + "/docs/wasm/" + file,
      "https://rgrluo.github.io/anytts-zh/wasm/" + file
    ];
  }

  var ENGINES = [
    {
      id: "chotu",
      label: "Chotu TTS · 中英",
      name: "Chotu TTS",
      size: "约 1.5 MB",
      kind: "chotu",
      voices: VOICES,
      credit: "Powered by Chotu TTS, run in browser locally",
      creditUrl: "https://github.com/tyrchen/chotu-tts-rs"
    },
    {
      id: "anytts-tiny",
      label: "AnyTTS tiny · 中文",
      name: "AnyTTS-ZH tiny",
      size: "约 0.35 MB",
      kind: "anytts",
      voices: ANYTTS_VOICES,
      wasmUrls: anyttsWasmUrls("tiny_3bit.wasm"),
      credit: "Powered by AnyTTS-ZH, run in browser locally",
      creditUrl: "https://github.com/rgrluo/anytts-zh"
    },
    {
      id: "anytts-s",
      label: "AnyTTS s_q3 · 中文",
      name: "AnyTTS-ZH s_q3",
      size: "约 1.2 MB",
      kind: "anytts",
      voices: ANYTTS_VOICES,
      wasmUrls: anyttsWasmUrls("s_q3.wasm"),
      credit: "Powered by AnyTTS-ZH, run in browser locally",
      creditUrl: "https://github.com/rgrluo/anytts-zh"
    }
  ];

  var RATES = [
    { value: 0.75, label: "0.75×" },
    { value: 1, label: "1×" },
    { value: 1.25, label: "1.25×" },
    { value: 1.5, label: "1.5×" },
    { value: 2, label: "2×" }
  ];

  var DEFAULT_ENGINE = "chotu";
  var DEFAULT_VOICE = "zf_wenjing";
  var DEFAULT_RATE = 1;
  var CACHE_LIMIT = 10;
  var SENTENCE_GAP = 110;
  var STORAGE_ENGINE = "jiege-blog-tts-engine";
  var STORAGE_VOICE = "jiege-blog-tts-voice";
  var STORAGE_RATE = "jiege-blog-tts-rate";

  var ICONS = {
    speaker:
      '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3c0-1.77-1.02-3.29-2.5-4.03v8.05c1.48-.73 2.5-2.25 2.5-4.02zM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77z"/></svg>',
    play: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M8 5v14l11-7z"/></svg>',
    pause:
      '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 5h4v14H6zm8 0h4v14h-4z"/></svg>',
    replay:
      '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 5V1L7 6l5 5V7c3.31 0 6 2.69 6 6s-2.69 6-6 6-6-2.69-6-6H4c0 4.42 3.58 8 8 8s8-3.58 8-8-3.58-8-8-8z"/></svg>',
    prev: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 6h2v12H6zm3.5 6 8.5 6V6z"/></svg>',
    next: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>',
    close:
      '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"/></svg>'
  };

  var CSS = [
    ".tts-player button:focus-visible,.tts-player select:focus-visible{outline:2px solid var(--md-accent-fg-color,#448aff);outline-offset:2px;}",
    ".md-typeset .tts-speaking{background:rgba(68,138,255,.12);background:color-mix(in srgb,var(--md-accent-fg-color,#448aff) 14%,transparent);box-shadow:-3px 0 0 var(--md-accent-fg-color,#448aff);border-radius:4px;scroll-margin-top:90px;scroll-margin-bottom:160px;transition:background .2s ease,box-shadow .2s ease;}",
    ".tts-player{position:fixed;z-index:100;left:50%;bottom:calc(16px + env(safe-area-inset-bottom,0px));transform:translateX(-50%);box-sizing:border-box;width:min(880px,calc(100vw - 24px));display:grid;grid-template-columns:minmax(0,1fr) auto auto auto;grid-template-areas:'info transport options close';align-items:center;column-gap:10px;padding:10px 12px;border-radius:14px;background:var(--md-default-bg-color,#fff);color:var(--md-default-fg-color,#222);border:1px solid var(--md-default-fg-color--lightest,rgba(127,127,127,.28));box-shadow:0 12px 34px rgba(0,0,0,.24);font-family:var(--md-text-font-family,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Noto Sans SC','PingFang SC',sans-serif);font-size:13px;line-height:1.35;color-scheme:light;}",
    "[data-md-color-scheme='slate'] .tts-player{color-scheme:dark;}",
    ".tts-player[hidden]{display:none !important;}",
    ".tts-info{grid-area:info;min-width:0;}",
    ".tts-title{font-size:12.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}",
    ".tts-status{margin-top:1px;font-size:12px;color:var(--md-default-fg-color--light,#666);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}",
    ".tts-progress{height:3px;margin-top:6px;border-radius:2px;overflow:hidden;background:var(--md-default-fg-color--lightest,rgba(127,127,127,.25));}",
    ".tts-progress>span{display:block;width:0;height:100%;border-radius:inherit;background:var(--md-primary-fg-color,#4051b5);transition:width .2s ease;}",
    ".tts-credit{display:inline-block;margin-top:4px;font-size:10.5px;line-height:1.2;color:var(--md-default-fg-color--light,#666);text-decoration:none;}",
    ".tts-credit:hover{color:var(--md-accent-fg-color,#448aff);text-decoration:underline;}",
    ".tts-transport{grid-area:transport;display:flex;align-items:center;gap:6px;}",
    ".tts-options{grid-area:options;display:flex;align-items:center;gap:6px;}",
    ".tts-close{grid-area:close;justify-self:end;}",
    ".tts-icon-btn{flex:0 0 auto;display:inline-flex;align-items:center;justify-content:center;width:34px;height:34px;padding:0;border-radius:50%;border:1px solid var(--md-default-fg-color--lightest,rgba(127,127,127,.28));background:var(--md-code-bg-color,rgba(127,127,127,.08));color:inherit;cursor:pointer;transition:background .15s ease,opacity .15s ease;-webkit-tap-highlight-color:transparent;}",
    ".tts-icon-btn:hover:not(:disabled){background:var(--md-default-fg-color--lightest,rgba(127,127,127,.2));}",
    ".tts-icon-btn:disabled{opacity:.35;cursor:default;}",
    ".tts-icon-btn--primary{background:var(--md-primary-fg-color,#4051b5);color:var(--md-primary-bg-color,#fff);border-color:transparent;}",
    ".tts-icon-btn--primary:hover:not(:disabled){background:var(--md-primary-fg-color,#4051b5);filter:brightness(1.08);}",
    ".tts-icon-btn svg{width:18px;height:18px;display:block;fill:currentColor;}",
    ".tts-close.tts-icon-btn{width:30px;height:30px;border-color:transparent;background:transparent;color:var(--md-default-fg-color--light,#666);}",
    ".tts-close.tts-icon-btn svg{width:16px;height:16px;}",
    ".tts-select{box-sizing:border-box;max-width:138px;padding:5px 6px;border-radius:8px;border:1px solid var(--md-default-fg-color--lightest,rgba(127,127,127,.28));background:var(--md-code-bg-color,rgba(127,127,127,.08));color:inherit;font:inherit;font-size:12px;line-height:1.3;cursor:pointer;}",
    ".tts-select--engine{max-width:150px;}",
    ".tts-select--rate{max-width:64px;}",
    ".tts-select option,.tts-select optgroup{background:var(--md-default-bg-color,#fff);color:var(--md-default-fg-color,#222);}",
    "body.tts-player-open{padding-bottom:100px;}",
    "@media (max-width:680px){",
    ".tts-player{grid-template-columns:minmax(0,1fr) auto;grid-template-areas:'info close' 'transport transport' 'options options';row-gap:8px;padding:9px 10px;bottom:calc(10px + env(safe-area-inset-bottom,0px));}",
    ".tts-options{justify-content:flex-end;flex-wrap:wrap;gap:4px;}",
    ".tts-select{max-width:134px;}",
    ".tts-select--engine{max-width:140px;}",
    ".tts-select--rate{max-width:56px;}",
    ".tts-icon-btn{width:32px;height:32px;}",
    "body.tts-player-open{padding-bottom:200px;}",
    "}",
    "@media (prefers-reduced-motion:reduce){.tts-speaking,.tts-progress>span,.tts-icon-btn{transition:none;}}"
  ].join("\n");

  var state = {
    article: null,
    title: "",
    sentences: [],
    engine: DEFAULT_ENGINE,
    voice: DEFAULT_VOICE,
    rate: DEFAULT_RATE,
    index: 0,
    offset: 0,
    active: false,
    paused: false,
    finished: false,
    phase: "idle",
    error: "",
    session: 0,
    source: null,
    playResolve: null,
    audioCtx: null,
    limiter: null,
    bufferDuration: 0,
    startedAt: 0,
    rateAtStart: 1,
    gapTimer: 0,
    gapResolve: null,
    activeBlock: null
  };

  var ui = {
    entry: null,
    entryBtn: null,
    player: null,
    title: null,
    status: null,
    progress: null,
    progressBar: null,
    toggle: null,
    prev: null,
    next: null,
    close: null,
    engine: null,
    voice: null,
    rate: null,
    credit: null
  };

  // ---------- 引擎（各自独立的内联 Worker） ----------

  var runtimes = {};
  var reqSeq = 0;
  var pending = new Map();
  var cache = new Map();
  var wakeLock = null;
  var wakeLockRequest = 0;

  function getEngine(id) {
    for (var i = 0; i < ENGINES.length; i++) {
      if (ENGINES[i].id === id) return ENGINES[i];
    }
    return ENGINES[0];
  }

  function getRuntime(id) {
    var rt = runtimes[id];
    if (!rt) {
      rt = { worker: null, url: "", promise: null, waiter: null, ready: false };
      runtimes[id] = rt;
    }
    return rt;
  }

  function isEngineReady(id) {
    var rt = runtimes[id];
    return !!(rt && rt.worker && rt.ready);
  }

  function buildWorkerSource() {
    return [
      "const CONFIGS = " + JSON.stringify(CHOTU_CONFIGS) + ";",
      "let ttsPromise = null;",
      "function withTimeout(promise, ms) {",
      "  return new Promise(function (resolve, reject) {",
      '    var timer = setTimeout(function () { reject(new Error("加载语音引擎超时")); }, ms);',
      "    promise.then(function (v) { clearTimeout(timer); resolve(v); }, function (e) { clearTimeout(timer); reject(e); });",
      "  });",
      "}",
      "async function tryCreate(cfg) {",
      "  var mod = await import(cfg.module);",
      '  if (!mod || !mod.ChotuTTS) throw new Error("语音模块缺少 ChotuTTS 导出");',
      "  return mod.ChotuTTS.create({",
      '    precision: "i8",',
      "    assetBaseUrl: cfg.assetBase,",
      "    modelUrl: cfg.modelUrl,",
      "    wasmJsUrl: cfg.wasmJs,",
      "    wasmUrl: cfg.wasm",
      "  });",
      "}",
      "function getTTS() {",
      "  if (!ttsPromise) {",
      "    ttsPromise = (async function () {",
      "      var lastErr = null;",
      "      for (var i = 0; i < CONFIGS.length; i++) {",
      "        try {",
      "          return await withTimeout(tryCreate(CONFIGS[i]), 25000);",
      "        } catch (err) {",
      "          lastErr = err;",
      "        }",
      "      }",
      '      throw lastErr || new Error("无法加载语音引擎");',
      "    })().catch(function (err) { ttsPromise = null; throw err; });",
      "  }",
      "  return ttsPromise;",
      "}",
      "function errorText(err) {",
      "  return String(err && err.message ? err.message : err);",
      "}",
      "let chain = Promise.resolve();",
      "self.onmessage = function (event) {",
      "  var msg = event.data || {};",
      '  if (msg.type === "init") {',
      "    chain = chain.then(async function () {",
      "      try {",
      "        await getTTS();",
      '        self.postMessage({ type: "ready" });',
      "      } catch (err) {",
      '        self.postMessage({ type: "initError", message: errorText(err) });',
      "      }",
      "    });",
      "    return;",
      "  }",
      '  if (msg.type === "synth") {',
      "    chain = chain.then(async function () {",
      "      try {",
      "        var tts = await getTTS();",
      "        var result = await tts.synthesize(msg.text, { voice: msg.voice });",
      "        var pcm = result.pcm;",
      '        self.postMessage({ type: "pcm", id: msg.id, pcm: pcm }, [pcm.buffer]);',
      "      } catch (err) {",
      '        self.postMessage({ type: "synthError", id: msg.id, message: errorText(err) });',
      "      }",
      "    });",
      "  }",
      "};"
    ].join("\n");
  }

  function buildAnyWorkerSource(engine) {
    return [
      "const WASM_URLS = " + JSON.stringify(engine.wasmUrls) + ";",
      "var runnerPromise = null;",
      "async function fetchWasm() {",
      "  var lastErr = null;",
      "  for (var i = 0; i < WASM_URLS.length; i++) {",
      "    try {",
      "      var res = await fetch(WASM_URLS[i]);",
      '      if (!res.ok) throw new Error("HTTP " + res.status);',
      "      return new Uint8Array(await res.arrayBuffer());",
      "    } catch (err) {",
      "      lastErr = err;",
      "    }",
      "  }",
      '  throw lastErr || new Error("无法加载 AnyTTS-ZH WASM");',
      "}",
      "function getRunner() {",
      "  if (!runnerPromise) {",
      "    runnerPromise = (async function () {",
      "      var wasmBytes = await fetchWasm();",
      "      var result = await WebAssembly.instantiate(wasmBytes, {",
      "        env: { on_pcm: function (ptr, n) {",
      "          if (chunkHandler && n > 0) chunkHandler(new Int16Array(mem.buffer, ptr, n));",
      "        } }",
      "      });",
      "      var ex = result.instance.exports;",
      "      var mem = ex.memory;",
      "      var chunkHandler = null;",
      "      ex.wasm_init();",
      "      var encoder = new TextEncoder();",
      "      function synthesize(text, seed) {",
      "        var buf = new Uint8Array(mem.buffer, ex.wasm_text_buf(), ex.wasm_text_cap());",
      "        var utf8 = encoder.encode(text);",
      "        var len = Math.min(utf8.length, buf.length - 1);",
      "        buf.set(utf8.subarray(0, len));",
      "        buf[len] = 0;",
      "        var parts = [];",
      "        var total = 0;",
      "        chunkHandler = function (view) {",
      "          var copy = new Int16Array(view.length);",
      "          copy.set(view);",
      "          parts.push(copy);",
      "          total += copy.length;",
      "        };",
      "        try {",
      "          ex.wasm_say(seed >>> 0);",
      "        } finally {",
      "          chunkHandler = null;",
      "        }",
      "        var out = new Float32Array(total);",
      "        var off = 0;",
      "        for (var p = 0; p < parts.length; p++) {",
      "          var part = parts[p];",
      "          for (var k = 0; k < part.length; k++) out[off + k] = part[k] / 32768;",
      "          off += part.length;",
      "        }",
      "        return out;",
      "      }",
      "      return { synthesize: synthesize };",
      "    })().catch(function (err) { runnerPromise = null; throw err; });",
      "  }",
      "  return runnerPromise;",
      "}",
      "var chain = Promise.resolve();",
      "self.onmessage = function (event) {",
      "  var msg = event.data || {};",
      '  if (msg.type === "init") {',
      "    chain = chain.then(async function () {",
      "      try {",
      "        await getRunner();",
      '        self.postMessage({ type: "ready" });',
      "      } catch (err) {",
      '        self.postMessage({ type: "initError", message: String(err && err.message || err) });',
      "      }",
      "    });",
      "    return;",
      "  }",
      '  if (msg.type === "synth") {',
      "    chain = chain.then(async function () {",
      "      try {",
      "        var runner = await getRunner();",
      "        var pcm = runner.synthesize(msg.text, " + ANYTTS_SEED + ");",
      '        self.postMessage({ type: "pcm", id: msg.id, pcm: pcm }, [pcm.buffer]);',
      "      } catch (err) {",
      '        self.postMessage({ type: "synthError", id: msg.id, message: String(err && err.message || err) });',
      "      }",
      "    });",
      "  }",
      "};"
    ].join("\n");
  }

  function friendlyEngineError(raw) {
    var message = String(raw || "");
    if (/failed to fetch|networkerror|load failed|network/i.test(message)) {
      return "语音资源加载失败，请检查网络后重试";
    }
    if (/timeout|超时/i.test(message)) {
      return "加载语音引擎超时，请检查网络后重试";
    }
    return "语音引擎加载失败，请稍后重试";
  }

  function friendlySynthError(raw) {
    var message = String(raw || "");
    if (/failed to fetch|networkerror|load failed|network/i.test(message)) {
      return "语音资源加载失败，请检查网络后重试";
    }
    return "语音合成失败，请重试";
  }

  function resetEngine(engineId, error) {
    var rt = getRuntime(engineId);
    var oldWorker = rt.worker;
    rt.worker = null;
    rt.ready = false;
    rt.promise = null;
    var waiter = rt.waiter;
    rt.waiter = null;
    if (oldWorker) {
      try {
        oldWorker.terminate();
      } catch (e) {
        // ignore
      }
    }
    if (waiter) waiter.reject(error || new Error("语音引擎不可用"));
    var ids = [];
    pending.forEach(function (value, id) {
      if (value.engine === engineId) ids.push(id);
    });
    for (var i = 0; i < ids.length; i++) {
      var item = pending.get(ids[i]);
      pending.delete(ids[i]);
      try {
        item.reject(error || new Error("语音引擎连接中断"));
      } catch (e) {
        // ignore
      }
    }
  }

  function handleEngineMessage(engineId, rt, event) {
    var msg = event.data || {};
    if (msg.type === "ready") {
      if (rt.waiter) rt.waiter.resolve();
      return;
    }
    if (msg.type === "initError") {
      console.warn("[blog-tts] engine init failed:", msg.message);
      resetEngine(engineId, new Error(friendlyEngineError(msg.message)));
      return;
    }
    if (msg.type === "pcm") {
      var ok = pending.get(msg.id);
      if (ok) {
        pending.delete(msg.id);
        ok.resolve(msg.pcm);
      }
      return;
    }
    if (msg.type === "synthError") {
      var failed = pending.get(msg.id);
      if (failed) {
        pending.delete(msg.id);
        console.warn("[blog-tts] synthesis failed:", msg.message);
        failed.reject(new Error(friendlySynthError(msg.message)));
      }
    }
  }

  function ensureEngine(engineId) {
    var engine = getEngine(engineId);
    var rt = getRuntime(engineId);
    if (rt.worker && rt.ready) return Promise.resolve();
    if (rt.promise) return rt.promise;
    var promise = new Promise(function (resolve, reject) {
      var w;
      try {
        if (!rt.url) {
          var source = engine.kind === "anytts" ? buildAnyWorkerSource(engine) : buildWorkerSource();
          rt.url = URL.createObjectURL(new Blob([source], { type: "text/javascript" }));
        }
        if (engine.kind === "anytts") w = new Worker(rt.url);
        else w = new Worker(rt.url, { type: "module" });
      } catch (err) {
        reject(new Error("当前浏览器无法启动语音引擎"));
        return;
      }
      rt.worker = w;
      rt.waiter = {
        resolve: function () {
          if (rt.worker !== w) return;
          rt.waiter = null;
          rt.ready = true;
          resolve();
        },
        reject: reject
      };
      w.addEventListener("message", function (event) {
        if (rt.worker !== w) return;
        handleEngineMessage(engineId, rt, event);
      });
      w.addEventListener("error", function () {
        if (rt.worker !== w) return;
        var err = rt.ready
          ? new Error("语音引擎运行出错，请重试")
          : new Error("语音引擎脚本加载失败，请检查网络");
        resetEngine(engineId, err);
      });
      w.addEventListener("messageerror", function () {
        if (rt.worker !== w) return;
        resetEngine(engineId, new Error("语音引擎通信失败，请重试"));
      });
      w.postMessage({ type: "init" });
    });
    rt.promise = promise;
    promise.catch(function () {
      if (rt.promise === promise) rt.promise = null;
    });
    return promise;
  }

  function requestSynth(text, voice, engineId) {
    return ensureEngine(engineId).then(function () {
      return new Promise(function (resolve, reject) {
        var rt = getRuntime(engineId);
        if (!rt.worker) {
          reject(new Error("语音引擎不可用"));
          return;
        }
        var id = ++reqSeq;
        pending.set(id, { resolve: resolve, reject: reject, engine: engineId });
        rt.worker.postMessage({ type: "synth", id: id, text: text, voice: voice });
      });
    });
  }

  function getPcm(index) {
    if (index < 0 || index >= state.sentences.length) return Promise.resolve(null);
    var engineId = state.engine;
    var voice = state.voice;
    var text = state.sentences[index].text;
    var key = engineId + "\u0000" + voice + "\u0000" + text;
    var cached = cache.get(key);
    if (cached) {
      cache.delete(key);
      cache.set(key, cached);
      return cached;
    }
    var promise = requestSynth(text, voice, engineId);
    cache.set(key, promise);
    while (cache.size > CACHE_LIMIT) {
      var oldest = cache.keys().next().value;
      cache.delete(oldest);
    }
    promise.catch(function () {
      if (cache.get(key) === promise) cache.delete(key);
    });
    return promise;
  }

  function prefetch(index) {
    if (index < 0 || index >= state.sentences.length) return;
    getPcm(index).catch(function () {
      // 预取失败会在真正播放时重试
    });
  }

  // ---------- 播放 ----------

  function ensureAudioContext() {
    if (!state.audioCtx) {
      var Ctor = window.AudioContext || window.webkitAudioContext;
      if (!Ctor) throw new Error("当前浏览器不支持 Web Audio");
      // 使用设备默认采样率：Firefox/macOS 下强制 sampleRate: 24000 可能导致
      // AudioContext 永远停在 suspended。PCM 缓冲仍按 24000 Hz 创建，
      // Web Audio 会在播放时自动重采样。
      var ctx = new Ctor();
      var limiter = null;
      try {
        limiter = ctx.createDynamicsCompressor();
        limiter.threshold.value = -1.5;
        limiter.knee.value = 3;
        limiter.ratio.value = 20;
        limiter.attack.value = 0.001;
        limiter.release.value = 0.04;
        limiter.connect(ctx.destination);
      } catch (e) {
        limiter = null;
      }
      state.audioCtx = ctx;
      state.limiter = limiter;
    }
    if (state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(function () {});
    }
    return state.audioCtx;
  }

  function stopSource() {
    var source = state.source;
    state.source = null;
    if (source) {
      source.onended = null;
      try {
        source.stop();
      } catch (e) {
        // ignore
      }
      try {
        source.disconnect();
      } catch (e) {
        // ignore
      }
    }
    var resolve = state.playResolve;
    state.playResolve = null;
    if (resolve) resolve();
  }

  function currentOffset() {
    if (!state.source || !state.audioCtx) return state.offset || 0;
    var elapsed = (state.audioCtx.currentTime - state.startedAt) * state.rateAtStart;
    var value = (state.offset || 0) + Math.max(0, elapsed);
    return Math.max(0, Math.min(state.bufferDuration || value, value));
  }

  function playPcm(pcm, session) {
    return new Promise(function (resolve) {
      if (state.session !== session || state.paused || state.finished) {
        resolve();
        return;
      }
      var ctx = ensureAudioContext();
      var buffer = ctx.createBuffer(1, pcm.length, 24000);
      buffer.getChannelData(0).set(pcm);
      var source = ctx.createBufferSource();
      source.buffer = buffer;
      source.playbackRate.value = state.rate;
      source.connect(state.limiter || ctx.destination);
      state.source = source;
      state.bufferDuration = buffer.duration;
      state.rateAtStart = state.rate;
      var offset = Math.max(0, Math.min(state.offset || 0, Math.max(0, buffer.duration - 0.02)));
      state.offset = offset;
      state.startedAt = ctx.currentTime + 0.025;
      var done = false;
      state.playResolve = function () {
        if (done) return;
        done = true;
        resolve();
      };
      source.onended = function () {
        if (state.source === source) state.source = null;
        var finish = state.playResolve;
        state.playResolve = null;
        if (finish) finish();
      };
      try {
        source.start(state.startedAt, offset);
      } catch (err) {
        if (state.source === source) state.source = null;
        var finishOnError = state.playResolve;
        state.playResolve = null;
        if (finishOnError) finishOnError();
      }
    });
  }

  function clearGap() {
    if (state.gapTimer) {
      clearTimeout(state.gapTimer);
      state.gapTimer = 0;
    }
    var resolve = state.gapResolve;
    state.gapResolve = null;
    if (resolve) resolve();
  }

  function gap(ms) {
    return new Promise(function (resolve) {
      clearGap();
      state.gapResolve = resolve;
      state.gapTimer = window.setTimeout(function () {
        state.gapTimer = 0;
        var done = state.gapResolve;
        state.gapResolve = null;
        if (done) done();
      }, ms);
    });
  }

  function clearActiveBlock() {
    if (state.activeBlock) {
      state.activeBlock.classList.remove("tts-speaking");
      state.activeBlock = null;
    }
  }

  function setActiveBlock(index) {
    var sentence = state.sentences[index];
    var block = sentence && sentence.block;
    if (state.activeBlock === block) return;
    clearActiveBlock();
    if (!block) return;
    block.classList.add("tts-speaking");
    state.activeBlock = block;
    var rect = block.getBoundingClientRect();
    var viewTop = 80;
    var viewBottom = window.innerHeight - 160;
    if (rect.top < viewTop || rect.bottom > viewBottom) {
      var reduceMotion =
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      var longBlock = rect.height > window.innerHeight * 0.6;
      block.scrollIntoView({
        behavior: reduceMotion ? "auto" : "smooth",
        block: longBlock ? "start" : "center"
      });
    }
  }

  function acquireWakeLock() {
    if (!("wakeLock" in navigator)) return;
    if (document.visibilityState !== "visible" || wakeLock) return;
    var request = ++wakeLockRequest;
    navigator.wakeLock
      .request("screen")
      .then(function (lock) {
        if (request !== wakeLockRequest || !state.active || state.paused || state.finished) {
          try {
            lock.release();
          } catch (e) {
            // ignore
          }
          return;
        }
        wakeLock = lock;
        lock.addEventListener("release", function () {
          if (wakeLock === lock) wakeLock = null;
        });
      })
      .catch(function () {});
  }

  function releaseWakeLock() {
    wakeLockRequest += 1;
    var lock = wakeLock;
    wakeLock = null;
    if (lock) {
      try {
        lock.release();
      } catch (e) {
        // ignore
      }
    }
  }

  async function pump(session) {
    try {
      var engineId = state.engine;
      if (!isEngineReady(engineId)) {
        state.phase = "loading";
        state.error = "";
        updateUI();
      }
      await ensureEngine(engineId);
      if (state.session !== session) return;

      while (state.session === session && !state.finished && state.index < state.sentences.length) {
        var idx = state.index;
        setActiveBlock(idx);
        state.phase = "synth";
        state.error = "";
        updateUI();
        updateMediaSession();

        var pcm = await getPcm(idx);
        if (state.session !== session) return;
        if (state.paused) return;
        if (!pcm || pcm.length === 0) {
          state.index += 1;
          state.offset = 0;
          if (state.index >= state.sentences.length) {
            finishPlayback();
            return;
          }
          setActiveBlock(state.index);
          updateUI();
          continue;
        }

        prefetch(idx + 1);
        state.phase = "playing";
        updateUI();
        updateMediaSession();
        acquireWakeLock();

        await playPcm(pcm, session);
        if (state.session !== session) return;
        if (state.paused) return;

        state.index += 1;
        state.offset = 0;
        if (state.index >= state.sentences.length) {
          finishPlayback();
          return;
        }
        setActiveBlock(state.index);
        updateUI();
        await gap(SENTENCE_GAP);
        if (state.session !== session) return;
        if (state.paused) return;
      }
    } catch (err) {
      if (state.session !== session) return;
      console.warn("[blog-tts]", err);
      state.phase = "error";
      state.paused = true;
      state.error = (err && err.message) || "朗读失败，请重试";
      releaseWakeLock();
      updateUI();
      updateMediaSession();
    }
  }

  function beginPump() {
    if (!state.active) return;
    clearGap();
    state.paused = false;
    state.error = "";
    state.phase = isEngineReady(state.engine) ? "synth" : "loading";
    state.session += 1;
    var session = state.session;
    ensureAudioContext();
    updateUI();
    updateMediaSession();
    pump(session);
  }

  function startFrom(index) {
    if (!state.sentences.length) return;
    var target = Math.max(0, Math.min(index, state.sentences.length - 1));
    state.active = true;
    state.finished = false;
    state.paused = false;
    state.error = "";
    state.index = target;
    state.offset = 0;
    stopSource();
    clearGap();
    ensureAudioContext();
    showPlayer();
    beginPump();
  }

  function pausePlayback() {
    if (!state.active || state.paused || state.finished) return;
    state.offset = currentOffset();
    state.session += 1;
    state.paused = true;
    state.phase = "paused";
    clearGap();
    stopSource();
    releaseWakeLock();
    updateUI();
    updateMediaSession();
  }

  function finishPlayback() {
    state.session += 1;
    clearGap();
    stopSource();
    state.finished = true;
    state.paused = false;
    state.phase = "finished";
    state.index = state.sentences.length;
    state.offset = 0;
    clearActiveBlock();
    releaseWakeLock();
    updateUI();
    updateMediaSession();
  }

  function closePlayer() {
    state.session += 1;
    state.active = false;
    state.paused = false;
    state.finished = false;
    state.phase = "idle";
    state.error = "";
    state.index = 0;
    state.offset = 0;
    clearGap();
    stopSource();
    clearActiveBlock();
    cache.clear();
    releaseWakeLock();
    if (ui.player) ui.player.hidden = true;
    document.body.classList.remove("tts-player-open");
    if (state.audioCtx && state.audioCtx.state === "running") {
      state.audioCtx.suspend().catch(function () {});
    }
    updateMediaSession();
  }

  function togglePlayback() {
    if (!state.active || state.finished) {
      startFrom(0);
      return;
    }
    if (state.paused) beginPump();
    else pausePlayback();
  }

  function prevSentence() {
    if (!state.active || state.finished) {
      startFrom(state.finished ? state.sentences.length - 1 : 0);
      return;
    }
    startFrom(Math.max(0, state.index - 1));
  }

  function nextSentence() {
    if (!state.active || state.finished) return;
    if (state.index >= state.sentences.length - 1) return;
    startFrom(state.index + 1);
  }

  function currentEngine() {
    return getEngine(state.engine);
  }

  function setVoice(value) {
    if (!currentEngine().voices.some(function (v) { return v.id === value; })) return;
    if (state.voice === value) return;
    var wasActive = state.active;
    var wasFinished = state.finished;
    var wasPaused = state.paused;
    state.voice = value;
    if (state.engine === "chotu") writeStorage(STORAGE_VOICE, value);
    cache.clear();
    updateUI();
    updateMediaSession();
    if (wasActive && !wasFinished) {
      if (wasPaused) {
        state.offset = 0;
        state.paused = true;
        state.phase = "paused";
        state.error = "";
        updateUI();
      } else {
        state.offset = 0;
        state.paused = false;
        stopSource();
        clearGap();
        beginPump();
      }
    }
  }

  function setEngine(value) {
    var engine = getEngine(value);
    if (engine.id !== value) return;
    if (state.engine === value) return;
    var wasActive = state.active;
    var wasFinished = state.finished;
    var wasPaused = state.paused;
    state.engine = value;
    writeStorage(STORAGE_ENGINE, value);
    if (value === "chotu") {
      state.voice = readStorage(STORAGE_VOICE, DEFAULT_VOICE, function (v) {
        return VOICES.some(function (item) { return item.id === v; });
      });
    } else {
      state.voice = "default";
    }
    cache.clear();
    populateVoiceSelect(engine);
    updateUI();
    updateMediaSession();
    if (wasActive && !wasFinished) {
      if (wasPaused) {
        state.offset = 0;
        state.paused = true;
        state.phase = "paused";
        state.error = "";
        updateUI();
      } else {
        state.offset = 0;
        state.paused = false;
        stopSource();
        clearGap();
        beginPump();
      }
    }
  }

  function setRate(value) {
    var rate = Number(value);
    if (!RATES.some(function (r) { return r.value === rate; })) return;
    if (state.rate === rate) return;
    if (state.active && !state.paused && !state.finished && state.source) {
      state.offset = currentOffset();
      state.rate = rate;
      writeStorage(STORAGE_RATE, String(rate));
      stopSource();
      beginPump();
    } else {
      state.rate = rate;
      writeStorage(STORAGE_RATE, String(rate));
      updateUI();
    }
    updateMediaSession();
  }

  // ---------- MediaSession / 持久化 ----------

  function voiceName(id) {
    var voices = currentEngine().voices;
    for (var i = 0; i < voices.length; i++) {
      if (voices[i].id === id) return voices[i].name;
    }
    return id;
  }

  function updateMediaSession() {
    if (!("mediaSession" in navigator)) return;
    try {
      if (!state.active) {
        navigator.mediaSession.playbackState = "none";
        return;
      }
      var total = state.sentences.length;
      var current = Math.min(state.index + 1, total);
      if (typeof MediaMetadata !== "undefined") {
        navigator.mediaSession.metadata = new MediaMetadata({
          title: state.title || document.title,
          artist: currentEngine().name + " 本地朗读",
          album: voiceName(state.voice) + " · 第 " + current + " / " + total + " 句"
        });
      }
      navigator.mediaSession.playbackState =
        state.paused || state.finished ? "paused" : "playing";
      var handlers = {
        play: function () {
          if (!state.active) return;
          if (state.finished) startFrom(0);
          else if (state.paused) beginPump();
        },
        pause: function () {
          if (state.active && !state.paused && !state.finished) pausePlayback();
        },
        previoustrack: function () {
          if (state.active) prevSentence();
        },
        nexttrack: function () {
          if (state.active) nextSentence();
        },
        stop: function () {
          closePlayer();
        }
      };
      Object.keys(handlers).forEach(function (key) {
        try {
          navigator.mediaSession.setActionHandler(key, handlers[key]);
        } catch (e) {
          // 某些浏览器不支持个别 action
        }
      });
    } catch (e) {
      // ignore
    }
  }

  function writeStorage(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (e) {
      // ignore
    }
  }

  function readStorage(key, fallback, validate) {
    try {
      var value = window.localStorage.getItem(key);
      if (value !== null && validate(value)) return value;
    } catch (e) {
      // ignore
    }
    return fallback;
  }

  // ---------- UI ----------

  function injectStyles() {
    if (document.getElementById("blog-tts-styles")) return;
    var style = document.createElement("style");
    style.id = "blog-tts-styles";
    style.textContent = CSS;
    document.head.appendChild(style);
  }

  function showPlayer() {
    if (!ui.player) return;
    ui.player.hidden = false;
    document.body.classList.add("tts-player-open");
  }

  function statusText() {
    var total = state.sentences.length;
    var current = Math.min(state.index + 1, total);
    switch (state.phase) {
      case "loading":
        return "正在加载 " + currentEngine().name + "（" + currentEngine().size + "）…";
      case "synth":
        return "正在准备第 " + current + " / " + total + " 句…";
      case "playing":
        return "正在朗读第 " + current + " / " + total + " 句";
      case "paused":
        return "已暂停 · 第 " + current + " / " + total + " 句";
      case "finished":
        return "已朗读完 · 共 " + total + " 句";
      case "error":
        return state.error || "朗读失败，请重试";
      default:
        return "";
    }
  }

  function updateUI() {
    if (!ui.player) return;
    if (ui.title) ui.title.textContent = state.title;
    var text = statusText();
    if (ui.status) {
      ui.status.textContent = text;
      ui.status.title = text;
    }

    var total = state.sentences.length;
    var percent = 0;
    if (state.finished) percent = 100;
    else if (state.active && total > 0) {
      percent = Math.max(0, Math.min(100, ((state.index + 0.5) / total) * 100));
    }
    if (ui.progressBar) {
      ui.progressBar.style.width = percent.toFixed(2) + "%";
    }
    if (ui.progress) {
      ui.progress.setAttribute("aria-valuenow", String(Math.round(percent)));
    }

    if (ui.toggle) {
      var icon = ICONS.play;
      var label = "开始朗读";
      if (state.finished) {
        icon = ICONS.replay;
        label = "重新朗读";
      } else if (state.paused) {
        icon = ICONS.play;
        label = state.phase === "error" ? "重试朗读" : "继续朗读";
      } else if (state.active) {
        icon = ICONS.pause;
        label = "暂停朗读";
      }
      ui.toggle.innerHTML = icon;
      ui.toggle.setAttribute("aria-label", label);
      ui.toggle.title = label;
    }

    if (ui.prev) {
      ui.prev.disabled = !state.active;
    }
    if (ui.next) {
      ui.next.disabled = !state.active || state.finished || state.index >= total - 1;
    }
    var engine = currentEngine();
    if (ui.engine && ui.engine.value !== state.engine) ui.engine.value = state.engine;
    if (ui.credit) {
      if (ui.credit.textContent !== engine.credit) ui.credit.textContent = engine.credit;
      if (ui.credit.href !== engine.creditUrl) ui.credit.href = engine.creditUrl;
    }
    if (ui.voice) {
      if (ui.voice.value !== state.voice) ui.voice.value = state.voice;
      var hideVoice = engine.voices.length <= 1;
      if (ui.voice.hidden !== hideVoice) ui.voice.hidden = hideVoice;
      if (ui.voice.disabled !== hideVoice) ui.voice.disabled = hideVoice;
    }
    if (ui.rate && Number(ui.rate.value) !== state.rate) ui.rate.value = String(state.rate);
  }

  function populateVoiceSelect(engine) {
    if (!ui.voice) return;
    ui.voice.innerHTML = "";
    var groups = {};
    engine.voices.forEach(function (voice) {
      var group = groups[voice.group];
      if (!group) {
        group = document.createElement("optgroup");
        group.label = voice.group;
        groups[voice.group] = group;
        ui.voice.appendChild(group);
      }
      var option = document.createElement("option");
      option.value = voice.id;
      option.textContent = voice.label;
      group.appendChild(option);
    });
    ui.voice.value = state.voice;
    ui.voice.hidden = engine.voices.length <= 1;
    ui.voice.disabled = engine.voices.length <= 1;
  }

  function buildUI(article) {
    injectStyles();

    var entry = document.createElement("button");
    entry.type = "button";
    entry.className = "md-content__button md-icon tts-entry__btn";
    entry.setAttribute("aria-label", "朗读本文（试用）");
    entry.title = "朗读本文（试用）";
    entry.innerHTML = ICONS.speaker;

    var h1 = article.querySelector("h1");
    if (h1 && h1.parentNode === article) {
      h1.insertAdjacentElement("beforebegin", entry);
    } else {
      article.insertBefore(entry, article.firstChild);
    }

    var player = document.createElement("div");
    player.className = "tts-player";
    player.hidden = true;
    player.setAttribute("role", "region");
    player.setAttribute("aria-label", "文章朗读控制");
    player.innerHTML =
      '<div class="tts-info">' +
      '<div class="tts-title"></div>' +
      '<div class="tts-status" aria-live="polite"></div>' +
      '<div class="tts-progress" role="progressbar" aria-label="朗读进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span></span></div>' +
      '<a class="tts-credit" href="https://github.com/tyrchen/chotu-tts-rs" target="_blank" rel="noopener noreferrer"></a>' +
      "</div>" +
      '<div class="tts-transport">' +
      '<button type="button" class="tts-icon-btn" data-tts="prev" aria-label="上一句" title="上一句">' +
      ICONS.prev +
      "</button>" +
      '<button type="button" class="tts-icon-btn tts-icon-btn--primary" data-tts="toggle" aria-label="开始朗读" title="开始朗读">' +
      ICONS.play +
      "</button>" +
      '<button type="button" class="tts-icon-btn" data-tts="next" aria-label="下一句" title="下一句">' +
      ICONS.next +
      "</button>" +
      "</div>" +
      '<div class="tts-options">' +
      '<select class="tts-select tts-select--engine" data-tts="engine" aria-label="朗读引擎" title="朗读引擎"></select>' +
      '<select class="tts-select" data-tts="voice" aria-label="朗读音色" title="朗读音色"></select>' +
      '<select class="tts-select tts-select--rate" data-tts="rate" aria-label="朗读语速" title="朗读语速"></select>' +
      "</div>" +
      '<button type="button" class="tts-icon-btn tts-close" data-tts="close" aria-label="停止并关闭朗读" title="停止并关闭朗读">' +
      ICONS.close +
      "</button>";
    document.body.appendChild(player);

    ui.entry = entry;
    ui.entryBtn = entry;
    ui.player = player;
    ui.title = player.querySelector(".tts-title");
    ui.status = player.querySelector(".tts-status");
    ui.progress = player.querySelector(".tts-progress");
    ui.progressBar = player.querySelector(".tts-progress > span");
    ui.toggle = player.querySelector('[data-tts="toggle"]');
    ui.prev = player.querySelector('[data-tts="prev"]');
    ui.next = player.querySelector('[data-tts="next"]');
    ui.close = player.querySelector('[data-tts="close"]');
    ui.engine = player.querySelector('[data-tts="engine"]');
    ui.voice = player.querySelector('[data-tts="voice"]');
    ui.rate = player.querySelector('[data-tts="rate"]');
    ui.credit = player.querySelector(".tts-credit");

    ENGINES.forEach(function (engine) {
      var option = document.createElement("option");
      option.value = engine.id;
      option.textContent = engine.label;
      ui.engine.appendChild(option);
    });
    RATES.forEach(function (rate) {
      var option = document.createElement("option");
      option.value = String(rate.value);
      option.textContent = rate.label;
      ui.rate.appendChild(option);
    });
    ui.engine.value = state.engine;
    populateVoiceSelect(currentEngine());
    ui.rate.value = String(state.rate);

    ui.entryBtn.addEventListener("click", function () {
      if (!state.active || state.finished) startFrom(0);
      else if (state.paused) beginPump();
      else showPlayer();
    });
    ui.toggle.addEventListener("click", togglePlayback);
    ui.prev.addEventListener("click", prevSentence);
    ui.next.addEventListener("click", nextSentence);
    ui.close.addEventListener("click", closePlayer);
    ui.engine.addEventListener("change", function (event) {
      setEngine(event.target.value);
    });
    ui.voice.addEventListener("change", function (event) {
      setVoice(event.target.value);
    });
    ui.rate.addEventListener("change", function (event) {
      setRate(event.target.value);
    });
    ui.player.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closePlayer();
    });

    updateUI();
  }

  // ---------- 文章抽取与分句 ----------

  function normalizeText(value) {
    return String(value || "")
      .replace(/[\u200B-\u200D\uFEFF\u00AD]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function getTitle(article) {
    var h1 = article.querySelector("h1");
    if (h1) {
      var clone = h1.cloneNode(true);
      Array.prototype.forEach.call(clone.querySelectorAll(".headerlink"), function (node) {
        node.remove();
      });
      var text = normalizeText(clone.textContent);
      if (text) return text;
    }
    var fallback = normalizeText(String(document.title || "").split(" - ")[0]);
    return fallback || "文章";
  }

  var SKIP_SELECTOR = [
    "pre",
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "canvas",
    "math",
    "mjx-container",
    "table",
    "button",
    "select",
    "textarea",
    "input",
    ".MathJax",
    ".arithmatex",
    ".mermaid",
    ".wavedrom",
    ".highlight",
    ".md-clipboard",
    ".headerlink",
    ".md-nav",
    ".md-search",
    ".md-header",
    ".md-footer",
    ".md-typeset__table",
    ".footnote",
    ".footnote-backref",
    ".tts-entry__btn",
    ".tts-player",
    "[hidden]",
    "[aria-hidden='true']"
  ].join(",");

  var BLOCK_SELECTOR =
    "h1,h2,h3,h4,h5,h6,p,li,blockquote,dt,dd,figcaption,summary,div";

  function splitSentences(text) {
    var chars = Array.from(text);
    var out = [];
    var buf = "";
    var closers = ["”", "’", '"', "'", "」", "』", "）", ")", "]", "】", "》", "〉"];
    var abbreviations = {
      mr: 1, mrs: 1, ms: 1, dr: 1, prof: 1, sr: 1, jr: 1, st: 1, vs: 1,
      etc: 1, eg: 1, ie: 1, fig: 1, no: 1, vol: 1, ch: 1, sec: 1, pp: 1,
      inc: 1, ltd: 1, co: 1, approx: 1
    };

    function flush() {
      var s = buf.trim();
      if (s) out.push(s);
      buf = "";
    }

    for (var i = 0; i < chars.length; i++) {
      var ch = chars[i];
      var prev = i > 0 ? chars[i - 1] : "";
      var next = i + 1 < chars.length ? chars[i + 1] : "";
      buf += ch;

      var terminal = false;
      if (ch === "。" || ch === "！" || ch === "？" || ch === "!" || ch === "?") {
        terminal = true;
      } else if (ch === ".") {
        if (!/\d/.test(prev) && (next === "" || /\s/.test(next) || closers.indexOf(next) !== -1)) {
          var before = buf.slice(0, -1);
          var word = before.match(/[A-Za-z]+$/);
          var isAbbreviation =
            word &&
            (word[0].length === 1 || abbreviations[word[0].toLowerCase()] === 1);
          if (!isAbbreviation) terminal = true;
        }
      }

      if (terminal) {
        while (i + 1 < chars.length && closers.indexOf(chars[i + 1]) !== -1) {
          i += 1;
          buf += chars[i];
        }
        while (i + 1 < chars.length && /[。！？!?]/.test(chars[i + 1])) {
          i += 1;
          buf += chars[i];
          while (i + 1 < chars.length && closers.indexOf(chars[i + 1]) !== -1) {
            i += 1;
            buf += chars[i];
          }
        }
        flush();
        continue;
      }

      if (buf.length >= 90 && /[，,；;：:]/.test(ch)) {
        flush();
        continue;
      }
      if (buf.length >= 220) {
        flush();
      }
    }
    flush();
    return out;
  }

  function extractArticle(article) {
    var groups = new Map();
    var walker = document.createTreeWalker(article, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        var parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        if (parent.closest(SKIP_SELECTOR)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    var node;
    while ((node = walker.nextNode())) {
      var parent = node.parentElement;
      if (!parent) continue;
      var block = parent.closest(BLOCK_SELECTOR) || parent;
      if (!block || !article.contains(block)) continue;
      var parts = groups.get(block);
      if (!parts) {
        parts = [];
        groups.set(block, parts);
      }
      parts.push(node.nodeValue);
    }

    var sentences = [];
    groups.forEach(function (parts, block) {
      var raw = "";
      for (var i = 0; i < parts.length; i++) {
        var part = parts[i];
        if (raw && /[A-Za-z0-9]$/.test(raw) && /^[A-Za-z0-9]/.test(part)) raw += " ";
        raw += part;
      }
      var text = normalizeText(raw);
      if (!text) return;
      var pieces = splitSentences(text);
      for (var j = 0; j < pieces.length; j++) {
        if (/\p{L}/u.test(pieces[j])) {
          sentences.push({ text: pieces[j], block: block });
        }
      }
    });

    return { title: getTitle(article), sentences: sentences };
  }

  function findArticle() {
    var post = document.querySelector(".md-content--post");
    if (!post) return null;
    return post.querySelector("article.md-content__inner") || post.querySelector("article");
  }

  // ---------- 初始化 ----------

  function init() {
    if (ui.entry) return;
    if (typeof window.Worker !== "function") return;
    if (!(window.AudioContext || window.webkitAudioContext)) return;
    if (typeof URL.createObjectURL !== "function") return;

    var article = findArticle();
    if (!article) return;

    var extracted = extractArticle(article);
    if (!extracted.sentences.length) return;

    state.article = article;
    state.title = extracted.title;
    state.sentences = extracted.sentences;
    state.engine = readStorage(STORAGE_ENGINE, DEFAULT_ENGINE, function (value) {
      return ENGINES.some(function (engine) { return engine.id === value; });
    });
    if (state.engine === "chotu") {
      state.voice = readStorage(STORAGE_VOICE, DEFAULT_VOICE, function (value) {
        return VOICES.some(function (v) { return v.id === value; });
      });
    } else {
      state.voice = "default";
    }
    var savedRate = readStorage(STORAGE_RATE, String(DEFAULT_RATE), function (value) {
      return RATES.some(function (r) { return String(r.value) === value; });
    });
    state.rate = Number(savedRate);

    buildUI(article);
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && state.active && !state.paused && !state.finished) {
      acquireWakeLock();
    }
  });

  window.addEventListener("pagehide", function () {
    state.session += 1;
    clearGap();
    stopSource();
    releaseWakeLock();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
