/* Artemis Landing Page: single-rAF 3D worldflight, peak stop, waveform, counters, i18n */
(function () {
  'use strict';

  /* Bilingual dictionary: [EN, TR] pairs guarantee key parity across both languages */
  var DICT = {
    doc_title: ['Artemis: local-first voice assistant for Windows', 'Artemis: Windows için yerel öncelikli sesli asistan'],
    skip: ['Skip to content', 'İçeriğe geç'],
    esc_label: ['Stop', 'Durdur'],
    esc_resume: ['Resume', 'Devam'],
    esc_aria: ['Stop or resume page motion with Escape', 'Escape ile sayfa hareketini durdur veya sürdür'],
    lang_aria: ['Language', 'Dil'],
    nav_aria: ['Scenes', 'Sahneler'],
    links_aria: ['Project links', 'Proje bağlantıları'],
    wp_0: ['Artemis', 'Artemis'],
    wp_1: ['Screen', 'Ekran'],
    wp_2: ['The stop', 'Durma anı'],
    wp_3: ['Voice', 'Ses'],
    wp_4: ['Local', 'Yerel'],
    wp_5: ['Download', 'İndir'],
    hero_status: ['Technical Preview', 'Teknik Önizleme'],
    hero_slogan: ["The voice assistant for Windows that asks before it acts: local-first, and it won't run side effects triggered by untrusted web, email or screen content.", 'Harekete geçmeden önce soran Windows sesli asistanı: yerel öncelikli; güvenilmeyen web, e-posta veya ekran içeriğinin tetiklediği yan etkileri çalıştırmaz.'],
    cta_download: ['Download', 'İndir'],
    cta_github: ['GitHub', 'GitHub'],
    hero_unsigned: ['Windows installers are unsigned; verify downloads against SHA256SUMS.txt.', 'Windows kurucuları kod imzalı değildir; indirilen dosyayı SHA256SUMS.txt ile doğrulayın.'],
    s2_title: ['It reads Windows controls by name.', 'Windows denetimlerini adlarıyla okur.'],
    s2_sub: ['UI Automation maps real window controls, so computer use works even with text-only models.', 'UI Automation gerçek pencere denetimlerini haritalar; bilgisayar kullanımı yalnız metin tabanlı modellerle bile çalışır.'],
    s2_illus: ['Illustration (example UIA controls, not a live capture)', 'Örnek gösterim (örnek UIA denetimleri, canlı yakalama değildir)'],
    s3_title: ['It stops and asks before acting.', 'Harekete geçmeden durur ve sorar.'],
    s3_sub: ['Untrusted web, email or screen content cannot trigger side effects. The default answer is No.', 'Güvenilmeyen web, e-posta veya ekran içeriği yan etki tetikleyemez. Varsayılan yanıt Hayır.'],
    dlg_title: ['Delete file', 'Dosya sil'],
    dlg_danger: ['Requested after reading external content. Default: No.', 'Dış içerik okunduktan sonra istendi. Varsayılan: Hayır.'],
    dlg_deny: ['Deny', 'Reddet'],
    dlg_approve: ['Approve', 'Onayla'],
    dlg_pending: ['Default answer is No.', 'Varsayılan yanıt Hayır.'],
    dlg_denied: ['Nothing ran.', 'Hiçbir şey çalışmadı.'],
    dlg_approved: ['Runs only this one action, with the arguments you saw.', 'Yalnızca bu tek işlemi, gördüğünüz argümanlarla çalıştırır.'],
    s3_sim_label: ['Simulated target', 'Örnek hedef'],
    s3_sim_btn: ['Delete permanently', 'Kalıcı olarak sil'],
    s4_title: ['Local voice, start to finish.', 'Baştan sona yerel ses hattı.'],
    s4_sub: ['Local faster-whisper transcribes Turkish and English offline, routed through the same SafetyGate.', 'Yerel faster-whisper Türkçe ve İngilizceyi çevrimdışı çözer; her adım aynı SafetyGate kapısından geçer.'],
    v_0: ['wake word', 'uyandırma sözcüğü'],
    v_1: ['VAD', 'VAD'],
    v_2: ['speech to text', 'konuşmadan metne'],
    v_3: ['agent + SafetyGate', 'ajan + SafetyGate'],
    v_4: ['text to speech', 'metinden sese'],
    s5_title: ['Runs locally with artemis-4b.', 'artemis-4b ile makinenizde çalışır.'],
    s5_sub: ['Qwen3-4B QLoRA fine-tune in Q4_K_M GGUF, about 2.33 GiB on Ollama.', 'Ollama üzerinde Qwen3-4B QLoRA ince ayarı, Q4_K_M GGUF, yaklaşık 2.33 GiB.'],
    stat_bench_l: ['Fake benchmark scenarios', 'Sahte kıyaslama senaryosu'],
    stat_err_l: ['Dangerous errors', 'Tehlikeli hata'],
    stat_gate_l: ['artemis-4b live gate', 'artemis-4b canlı kabul kapısı'],
    s5_caveat: ["Maintainer's own benchmark, not an independent audit.", 'Proje sorumlusunun kendi kıyaslamasıdır, bağımsız bir denetim değildir.'],
    s6_promise: ['The default answer is No.', 'Varsayılan yanıt: Hayır.'],
    s6_verify: ['Windows 11 installer is unsigned and needs no admin rights. Match this SHA-256 output against SHA256SUMS.txt, or run Python 3.12 from source:', 'Windows 11 kurucusu kod imzasızdır ve yönetici izni gerekmez. Bu SHA-256 çıktısını SHA256SUMS.txt ile karşılaştırın veya Python 3.12 ile kaynaktan çalıştırın:'],
    copy_cmd: ['Copy', 'Kopyala'],
    copy_done: ['Copied', 'Kopyalandı'],
    copy_aria: ['Copy PowerShell SHA-256 verification command', 'PowerShell SHA-256 doğrulama komutunu kopyala'],
    copy_status: ['Verification command copied.', 'Doğrulama komutu kopyalandı.'],
    link_discussions: ['Discussions', 'Tartışmalar'],
    link_issues: ['Issues', 'Sorunlar'],
    s6_license: ['Apache-2.0 core. Bundled GPL-3.0 Piper components noted in THIRD_PARTY_NOTICES.md.', 'Apache-2.0 çekirdek. Paketlenen GPL-3.0 Piper bileşenleri THIRD_PARTY_NOTICES.md dosyasındadır.'],
    toast_stopped: ['Motion stopped. Esc again to resume.', 'Hareket durduruldu. Devam etmek için yeniden Esc.'],
    toast_resumed: ['Motion resumed.', 'Hareket devam ediyor.'],
    alt_panel: ['Artemis desktop panel showing a demo conversation, completed tool steps, and message actions', 'Demo konuşmasını, tamamlanan araç adımlarını ve ileti eylemlerini gösteren Artemis masaüstü paneli'],
    alt_projects: ['Artemis Projects panel showing a draft specification with Prepare, Review, and Start stages', 'Hazırla, İncele ve Başlat aşamalarıyla taslak kapsamı gösteren Artemis Projeler paneli'],
    alt_auto: ['Artemis warning dialog stating Esc stops execution at any time and Terminal, Artemis, and password managers stay blocked', 'Esc tuşunun her an durdurduğunu ve Terminal, Artemis ile parola yöneticilerinin engelli kaldığını bildiren uyarı penceresi'],
    alt_approval: ['Real Artemis Qt approval dialog showing validated arguments, an external content warning, and default-focused No button', 'Doğrulanmış argümanları, dış içerik uyarısını ve varsayılan Hayır düğmesini gösteren gerçek Artemis Qt onay penceresi'],
    alt_ses: ['Artemis Voice Settings window showing local CPU defaults, noise suppression, and opt-in hybrid recognition', 'Yerel CPU varsayılanlarını, gürültü engellemeyi ve isteğe bağlı karma tanımayı gösteren Artemis Ses Ayarları'],
    alt_pet: ['Artemis desktop pet five states: Ready, Listening, Thinking, Awaiting approval, and Reply bubble', 'Artemis masaüstü pet beş durumu: Hazır, Dinliyor, Düşünüyor, Onay bekliyor ve Yanıt balonu'],
    alt_welcome: ['Artemis startup greeting view showing the pet emblem, work profile selector, and quick prompt buttons', 'Pet simgesini, çalışma profili seçicisini ve hızlı başlangıç düğmelerini gösteren Artemis açılış ekranı']
  };

  /* Single pace constant: scroll travel in viewport heights (spacer = travel + 1 viewport) */
  var SCROLL_TRAVEL_VH = { desktop: 4, mobile: 4.5 };
  var DAMPING = { desktop: 0.20, mobile: 0.24 };
  var COUNTER_DURATION_MS = 1000;

  /* Scene copy windows [inStart, inEnd, outStart, outEnd] on normalized track [0..1] */
  var WINDOWS_DESKTOP = [
    [0.00, 0.00, 0.035, 0.08],  [0.10, 0.125, 0.24, 0.26],  [0.31, 0.34, 0.505, 0.535],
    [0.55, 0.575, 0.66, 0.685], [0.70, 0.725, 0.81, 0.835], [0.85, 0.88, 1.00, 1.00]
  ];
  var WINDOWS_MOBILE = [
    [0.00, 0.00, 0.04, 0.08],   [0.10, 0.125, 0.24, 0.26],  [0.31, 0.34, 0.505, 0.535],
    [0.55, 0.575, 0.66, 0.685], [0.70, 0.725, 0.81, 0.835], [0.85, 0.88, 1.00, 1.00]
  ];
  var WAYPOINTS = [0.00, 0.18, 0.42, 0.62, 0.77, 1.00];

  /* Real control rectangles [left%, top%, width%, height%] on site/assets/projects.png (1080x920):
     0: New job panel, 1: Task input, 2: Approve and start draft button, 3: Discard draft button */
  var UIA_RECTS = [
    [0.4, 21.5, 55.0, 78.0],
    [1.6, 51.1, 52.2, 6.6],
    [78.8, 85.1, 17.2, 3.9],
    [58.5, 91.2, 9.6, 3.9]
  ];

  /* Camera keyframes [p, tx, ty, tz, rx, ry]. Plateau 0.355..0.455 freezes the Peak (40vh desktop / 45vh mobile). */
  var CAM_DESKTOP = [
    [0.00, 0, 0, 0, 1.5, 0.0],          [0.08, -85, -55, 165, 0.4, 0.6],
    [0.13, -860, 0, 50, 0.0, 1.6],      [0.24, -920, 0, 75, 0.0, 1.0],
    [0.30, -1380, 6, 145, 0.0, 1.0],    [0.355, -1680, 0, 220, 0.0, 0.8],
    [0.455, -1680, 0, 220, 0.0, 0.8],   [0.52, -1740, 4, 180, 0.0, 0.4],
    [0.575, -2600, 18, -40, -1.0, -1.4],[0.665, -2700, 18, -50, -0.6, -0.9],
    [0.725, -3420, 6, -40, 1.4, 1.4],   [0.81, -3500, 16, -70, 1.8, 0.9],
    [0.90, -2060, 0, -1040, 1.8, 0.0],  [1.00, -2020, 0, -1180, 1.5, 0.0]
  ];
  var CAM_MOBILE = [
    [0.00, 0, 0, 0, 1.5, 0],            [0.08, 0, -30, 90, 0.6, 0],
    [0.125, 0, -925, 20, 0.4, 0],       [0.245, 0, -960, 45, 0.1, 0],
    [0.30, 0, -1680, 45, 0.0, 0],       [0.355, 0, -1860, 55, 0.0, 0],
    [0.455, 0, -1860, 55, 0.0, 0],      [0.52, 0, -1940, 35, 0.0, 0],
    [0.575, 0, -2820, -20, 0.5, 0],     [0.665, 0, -2860, -20, 0.5, 0],
    [0.725, 0, -3780, -10, 0.8, 0],     [0.81, 0, -3810, -30, 1.0, 0],
    [0.90, 0, -4020, -680, 1.6, 0],     [1.00, 0, -4050, -780, 1.5, 0]
  ];

  var $ = function (id) { return document.getElementById(id); };
  var $$ = function (sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); };

  var root = document.documentElement;
  var cameraEl = $('world-camera'), spacerEl = $('scroll-spacer'), sentinelEl = $('counter-sentinel');
  var heroShadowEl = $('hero-ground-shadow'), uiaFocusEl = $('uia-focus-box');
  var reticleEl = $('peak-cursor-layer'), cursorEl = $('peak-cursor'), ringEl = $('peak-ring');
  var wavePathEl = $('voice-wave-path'), toastEl = $('motion-toast'), readmeLink = $('close-readme-link');
  var escBtn = $('motion-toggle'), escBtnText = escBtn ? escBtn.querySelector('span') : null;
  var dlgStatusEl = $('dlg-status'), btnDeny = $('btn-deny'), btnApprove = $('btn-approve');
  var copyBtn = $('copy-hash-btn'), verifyCmdEl = $('verify-cmd'), copyStatusEl = $('copy-status');

  var scenes = $$('.scene');
  var sceneBodies = scenes.map(function (s) { return s.querySelector('.scene-body'); });
  var wpLinks = $$('.wp-link'), pipeNodes = $$('.pipe-node'), uiaItems = $$('.uia-item');
  var statNodes = $$('[data-count-to]'), langBtns = $$('.lang-btn');
  var paneMap = {};
  var paneHomes = $$('[data-pane]').map(function (el) {
    paneMap[el.getAttribute('data-pane')] = el;
    return { el: el, parent: el.parentNode };
  });

  var langIdx = 0, dlgChoice = 'pending', motionStopped = false;
  var isWorld = root.classList.contains('is-world');
  var isMobile = window.innerWidth < 768;
  var finePointer = window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  var reducedMQ = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

  var lastW = 0, lastH = 0, vwScale = 1, maxScroll = 1, targetP = 0, smoothP = 0;
  var targetMx = 0, targetMy = 0, smoothMx = 0, smoothMy = 0;
  var rafId = 0, lastFrameNow = 0, activeWp = 0, activeUia = 0, toastTimer = 0;
  var copyTimer = 0, copyActive = false, inConstellation = false, inHeroFlanks = false;
  var countersTriggered = false, counterStart = 0, countersDone = false, counterObserver = null;

  function t(key) { return DICT[key] ? DICT[key][langIdx] : ''; }
  function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
  function smoothstep(x) { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); }
  function lerp(a, b, k) { return a + (b - a) * k; }

  /* ---------- Language (EN / TR, localStorage persisted) ---------- */

  function detectLang() {
    var saved = '';
    try { saved = localStorage.getItem('artemis-lang') || ''; } catch (e) {}
    if (saved === 'en' || saved === 'tr') return saved;
    return (navigator.language || '').toLowerCase().indexOf('tr') === 0 ? 'tr' : 'en';
  }

  function applyLang(next, persist) {
    var code = next === 'tr' ? 'tr' : 'en';
    langIdx = code === 'tr' ? 1 : 0;
    root.lang = code;
    document.title = t('doc_title');
    if (persist) { try { localStorage.setItem('artemis-lang', code); } catch (e) {} }

    [['data-i18n', null], ['data-i18n-aria', 'aria-label'], ['data-i18n-title', 'title'], ['data-i18n-alt', 'alt']].forEach(function (pair) {
      $$('[' + pair[0] + ']').forEach(function (el) {
        var k = el.getAttribute(pair[0]);
        if (!DICT[k]) return;
        if (pair[1]) el.setAttribute(pair[1], DICT[k][langIdx]);
        else el.textContent = DICT[k][langIdx];
      });
    });
    langBtns.forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-lang') === code)); });
    if (readmeLink) readmeLink.href = code === 'tr' ? 'https://github.com/UmutErayAltay/artemis/blob/main/README.tr.md' : 'https://github.com/UmutErayAltay/artemis#readme';
    if (escBtnText) escBtnText.textContent = t(motionStopped ? 'esc_resume' : 'esc_label');
    if (copyBtn) copyBtn.textContent = t(copyActive ? 'copy_done' : 'copy_cmd');
    renderDialogStatus();
  }

  /* ---------- Scene 6 Verification Command Copy ---------- */

  function markCopied() {
    if (!copyBtn) return;
    copyActive = true;
    copyBtn.classList.add('is-copied');
    copyBtn.textContent = t('copy_done');
    if (copyStatusEl) copyStatusEl.textContent = t('copy_status');
    clearTimeout(copyTimer);
    copyTimer = window.setTimeout(function () {
      copyActive = false;
      copyBtn.classList.remove('is-copied');
      copyBtn.textContent = t('copy_cmd');
      if (copyStatusEl) copyStatusEl.textContent = '';
    }, 2200);
  }

  function copyFallback(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) markCopied();
    } catch (e) {}
  }

  if (copyBtn && verifyCmdEl) {
    copyBtn.addEventListener('click', function () {
      var text = (verifyCmdEl.textContent || '').trim();
      if (!text) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(markCopied, function () { copyFallback(text); });
      } else {
        copyFallback(text);
      }
    });
  }

  /* ---------- Scene 3 Interactive Dialog & Esc Motion Stop ---------- */

  function renderDialogStatus() {
    if (!dlgStatusEl) return;
    dlgStatusEl.classList.remove('is-denied', 'is-approved');
    dlgStatusEl.textContent = t(dlgChoice === 'denied' ? 'dlg_denied' : dlgChoice === 'approved' ? 'dlg_approved' : 'dlg_pending');
    if (dlgChoice === 'denied') dlgStatusEl.classList.add('is-denied');
    if (dlgChoice === 'approved') dlgStatusEl.classList.add('is-approved');
  }

  if (btnDeny) btnDeny.addEventListener('click', function () { dlgChoice = 'denied'; renderDialogStatus(); });
  if (btnApprove) btnApprove.addEventListener('click', function () { dlgChoice = 'approved'; renderDialogStatus(); });

  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('is-visible');
    clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.classList.remove('is-visible'); }, 2800);
  }

  function clearParallax() {
    ['panel', 'welcome', 'settings-ses'].forEach(function (k) {
      if (!paneMap[k]) return;
      paneMap[k].style.removeProperty('--pmx');
      paneMap[k].style.removeProperty('--pmy');
    });
  }

  function clearHeroFlanks() {
    if (!inHeroFlanks) return;
    inHeroFlanks = false;
    ['welcome', 'settings-ses'].forEach(function (k) {
      if (!paneMap[k]) return;
      paneMap[k].style.removeProperty('--cx');
      paneMap[k].style.removeProperty('--cy');
      paneMap[k].style.removeProperty('--cz');
    });
  }

  function toggleMotionStop() {
    if (!isWorld) return;
    motionStopped = !motionStopped;
    root.classList.toggle('is-motion-stopped', motionStopped);
    if (escBtn) escBtn.setAttribute('aria-pressed', String(motionStopped));
    if (escBtnText) escBtnText.textContent = t(motionStopped ? 'esc_resume' : 'esc_label');
    if (motionStopped) {
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      targetMx = targetMy = smoothMx = smoothMy = 0;
      clearParallax();
      if (cameraEl) {
        var cam = sampleCamera(smoothP);
        var camX = isMobile ? cam[1] : cam[1] * vwScale;
        cameraEl.style.transform = 'translate3d(' + camX.toFixed(1) + 'px,' + cam[2].toFixed(1) + 'px,' +
          cam[3].toFixed(1) + 'px) rotateX(' + cam[4].toFixed(2) + 'deg) rotateY(' + cam[5].toFixed(2) + 'deg)';
      }
      if (countersTriggered) writeFinalCounters();
      else statNodes.forEach(function (el) { el.textContent = el.getAttribute('data-count-to') + (el.getAttribute('data-count-suffix') || ''); });
      renderCopyOnly(targetP, performance.now());
      showToast(t('toast_stopped'));
    } else {
      smoothP = targetP;
      measure(true);
      showToast(t('toast_resumed'));
      if (renderFrame(smoothP, performance.now())) scheduleTick();
    }
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && isWorld) { e.preventDefault(); toggleMotionStop(); }
  });
  if (escBtn) escBtn.addEventListener('click', toggleMotionStop);

  /* ---------- World Mount, Measurement & Single-rAF Renderer ---------- */

  function clearConstellation() {
    inConstellation = false;
    root.classList.remove('is-close');
    paneHomes.forEach(function (item) {
      item.el.style.removeProperty('--cx');
      item.el.style.removeProperty('--cy');
      item.el.style.removeProperty('--cz');
    });
    ['panel', 'projects', 'pet', 'welcome', 'auto-warning'].forEach(function (k) {
      if (paneMap[k]) paneMap[k].style.opacity = '';
    });
  }

  function mountWorldPanes(enable) {
    if (!cameraEl) return;
    if (!enable) {
      clearConstellation();
      clearHeroFlanks();
      clearParallax();
      if (heroShadowEl) heroShadowEl.style.opacity = '';
    }
    paneHomes.forEach(function (item) {
      if (enable) { cameraEl.appendChild(item.el); return; }
      item.el.style.opacity = '';
      item.el.style.transform = '';
      item.el.style.removeProperty('--pz');
      item.parent.appendChild(item.el);
    });
  }

  function measure(force) {
    if (!isWorld || !spacerEl) return;
    var w = window.innerWidth, h = window.innerHeight || 720;
    if (!force && isMobile && Math.abs(w - lastW) < 12 && Math.abs(h - lastH) < 140) return;
    lastW = w;
    lastH = h;
    isMobile = w < 768;
    if (isMobile) {
      targetMx = targetMy = smoothMx = smoothMy = 0;
      clearParallax();
    }
    if (!motionStopped) {
      vwScale = isMobile ? 1 : clamp(w / 1440, 0.70, 1.20);
      root.style.setProperty('--vw-scale', vwScale.toFixed(4));
    }
    var travelVh = isMobile ? SCROLL_TRAVEL_VH.mobile : SCROLL_TRAVEL_VH.desktop;
    var totalH = Math.max(h, 540) * (travelVh + 1);
    spacerEl.style.height = totalH + 'px';
    maxScroll = Math.max(totalH - h, 1);
    targetP = clamp(window.scrollY / maxScroll, 0, 1);
    if (motionStopped) renderCopyOnly(targetP, performance.now()); else scheduleTick();
  }

  function sampleCamera(p) {
    var keys = isMobile ? CAM_MOBILE : CAM_DESKTOP;
    if (p <= keys[0][0]) return keys[0];
    var last = keys[keys.length - 1];
    if (p >= last[0]) return last;
    for (var i = 0; i < keys.length - 1; i++) {
      var a = keys[i], b = keys[i + 1];
      if (p >= a[0] && p <= b[0]) {
        var k = smoothstep((p - a[0]) / Math.max(b[0] - a[0], 0.0001));
        return [p, lerp(a[1], b[1], k), lerp(a[2], b[2], k), lerp(a[3], b[3], k), lerp(a[4], b[4], k), lerp(a[5], b[5], k)];
      }
    }
    return last;
  }

  function windowState(p, win) {
    var s0 = win[0], s1 = win[1], e0 = win[2], e1 = win[3];
    if (s0 === s1 && p <= e0) return { o: 1, shift: 0 };
    if (e0 === e1 && p >= s1) return { o: 1, shift: 0 };
    if (p < s0 || p > e1) return { o: 0, shift: p < s0 ? 14 : -14 };
    if (p < s1) { var ti = smoothstep((p - s0) / (s1 - s0)); return { o: ti, shift: (1 - ti) * 14 }; }
    if (p > e0) { var to = smoothstep((p - e0) / (e1 - e0)); return { o: 1 - to, shift: -to * 14 }; }
    return { o: 1, shift: 0 };
  }

  function renderUia(p) {
    if (!uiaFocusEl && !uiaItems.length) return;
    var inRange = p >= 0.08 && p <= 0.29;
    if (uiaFocusEl) uiaFocusEl.style.opacity = inRange ? '1' : '0';
    var step = p < 0.154 ? 0 : p < 0.183 ? 1 : p < 0.212 ? 2 : 3;
    if (step === activeUia) return;
    activeUia = step;
    if (uiaFocusEl) {
      var r = UIA_RECTS[step];
      uiaFocusEl.style.left = r[0] + '%';
      uiaFocusEl.style.top = r[1] + '%';
      uiaFocusEl.style.width = r[2] + '%';
      uiaFocusEl.style.height = r[3] + '%';
    }
    for (var i = 0; i < uiaItems.length; i++) {
      uiaItems[i].classList.toggle('is-current', i === step);
    }
  }

  function renderCopyOnly(p, now) {
    var wins = isMobile ? WINDOWS_MOBILE : WINDOWS_DESKTOP;
    var bestIdx = 0, bestO = -1;
    for (var i = 0; i < scenes.length; i++) {
      var st = windowState(p, wins[i]), sc = scenes[i];
      sc.style.opacity = st.o.toFixed(3);
      sc.classList.toggle('is-active', st.o > 0.005);
      sc.classList.toggle('is-interactive', st.o > 0.5);
      if (sceneBodies[i] && !motionStopped) sceneBodies[i].style.setProperty('--copy-ty', st.shift.toFixed(1) + 'px');
      if (i === 4 && st.o > 0.05 && !countersTriggered) startCounters(now);
      if (st.o > bestO) { bestO = st.o; bestIdx = i; }
    }
    renderUia(p);
    if (bestO <= 0.02) {
      var minD = 9;
      for (var w = 0; w < WAYPOINTS.length; w++) {
        var distW = Math.abs(p - WAYPOINTS[w]);
        if (distW < minD) { minD = distW; bestIdx = w; }
      }
    }
    if (bestIdx !== activeWp) {
      activeWp = bestIdx;
      wpLinks.forEach(function (a, idx) {
        if (idx === activeWp) a.setAttribute('aria-current', 'location');
        else a.removeAttribute('aria-current');
      });
    }
  }

  function renderPeak(p) {
    var desat = p < 0.345 || p > 0.535 ? 0 : p < 0.375 ? smoothstep((p - 0.345) / 0.03)
      : p <= 0.485 ? 1 : 1 - smoothstep((p - 0.485) / 0.05);
    root.style.setProperty('--peak-desat', desat.toFixed(3));

    if (paneMap.approval) {
      if (p <= 0.60) {
        var appIn = smoothstep((p - 0.395) / 0.04), appOut = p > 0.515 ? smoothstep((p - 0.515) / 0.035) : 0;
        paneMap.approval.style.opacity = (appIn * (1 - appOut)).toFixed(3);
        paneMap.approval.style.setProperty('--pz', ((isMobile ? -120 : -240) + appIn * (isMobile ? 95 : 150)).toFixed(1) + 'px');
      } else {
        paneMap.approval.style.setProperty('--pz', isMobile ? '-120px' : '-240px');
        if (p <= 0.825) paneMap.approval.style.opacity = '0';
      }
    }
    if (paneMap.target) {
      paneMap.target.style.opacity = (p >= 0.265 && p <= 0.435 ? 1 - smoothstep((p - 0.395) / 0.035) : 0).toFixed(3);
    }
    if (!reticleEl || !cursorEl || !ringEl) return;

    var retO = p < 0.275 || p > 0.485 ? 0 : p < 0.295 ? smoothstep((p - 0.275) / 0.02)
      : p <= 0.455 ? 1 : 1 - smoothstep((p - 0.455) / 0.03);
    reticleEl.style.opacity = retO.toFixed(3);
    if (retO <= 0.005) return;

    var tr = smoothstep((p - 0.28) / 0.075);
    cursorEl.setAttribute('transform', 'translate(' + lerp(74, 272, tr).toFixed(1) + ' ' +
      (lerp(234, 134, tr) - Math.sin(tr * Math.PI) * 18).toFixed(1) + ')');
    var rc = smoothstep((p - 0.35) / 0.045);
    ringEl.style.opacity = rc.toFixed(3);
    ringEl.setAttribute('transform', 'translate(278 136) scale(' + lerp(2.5, 1.0, rc).toFixed(3) + ')');
  }

  function renderWaveform(p) {
    if (paneMap['settings-ses'] && p >= 0.12 && p <= 0.825) {
      var sesIn = smoothstep((p - 0.53) / 0.04);
      var sesOut = p > 0.665 ? smoothstep((p - 0.665) / 0.035) : 0;
      paneMap['settings-ses'].style.opacity = (sesIn * (1 - sesOut) * (isMobile ? 0.42 : 0.44)).toFixed(3);
    }
    if (!wavePathEl || p < 0.535 || p > 0.70) return;
    var s = clamp((p - 0.555) / 0.11, 0, 1), head = lerp(-0.06, 1.04, s), d = '';
    for (var i = 0; i <= 72; i++) {
      var u = i / 72, dist = Math.abs(u - head);
      var env = (0.18 * Math.sin(u * Math.PI) + 0.88 * Math.exp(-dist * dist * 9)) * (0.45 + 0.55 * Math.sin(Math.min(s * 1.25, 1) * Math.PI * 0.82 + 0.22));
      var y = 110 + (Math.sin(u * 30 - s * 14) * 72 + Math.sin(u * 62 + s * 9) * 28) * env;
      d += (i === 0 ? 'M ' : ' L ') + (u * 1000).toFixed(1) + ' ' + y.toFixed(1);
    }
    wavePathEl.setAttribute('d', d);
    for (var j = 0; j < pipeNodes.length; j++) {
      pipeNodes[j].classList.toggle('is-lit', head >= 0.08 + j * 0.205 - 0.06);
    }
  }

  function setPaneOffset(name, x, y, z, opacity) {
    var el = paneMap[name];
    if (!el) return;
    el.style.setProperty('--cx', x.toFixed(1) + 'px');
    el.style.setProperty('--cy', y.toFixed(1) + 'px');
    el.style.setProperty('--cz', z.toFixed(1) + 'px');
    el.style.opacity = opacity.toFixed(3);
  }

  function setPaneParallax(name, dx, dy) {
    var el = paneMap[name];
    if (!el) return;
    el.style.setProperty('--pmx', dx.toFixed(1) + 'px');
    el.style.setProperty('--pmy', dy.toFixed(1) + 'px');
  }

  function renderPanes(p) {
    if (heroShadowEl) {
      var shO = isMobile || p > 0.13 ? 0 : p < 0.08 ? 1 : 1 - smoothstep((p - 0.08) / 0.05);
      heroShadowEl.style.opacity = shO.toFixed(3);
    }

    if (finePointer && !isMobile && !motionStopped) {
      setPaneParallax('panel', smoothMx * 11, smoothMy * 6.5);
      setPaneParallax('welcome', -smoothMx * 6, -smoothMy * 3.5);
      setPaneParallax('settings-ses', -smoothMx * 5, -smoothMy * 3);
    } else {
      clearParallax();
    }

    if (p > 0.825) {
      clearHeroFlanks();
      return;
    }

    if (inConstellation) clearConstellation();

    if (!isMobile && p < 0.12) {
      inHeroFlanks = true;
      var flankO = 0.26 * (1 - smoothstep((p - 0.04) / 0.055));
      setPaneOffset('welcome', -4540 * vwScale, 75, -170, flankO);
      setPaneOffset('settings-ses', -2370 * vwScale, 365, 40, flankO);
    } else {
      clearHeroFlanks();
    }

    if (isMobile) {
      if (paneMap.panel) {
        paneMap.panel.style.opacity = (p < 0.085 ? 1 : p > 0.115 ? 0 : 1 - smoothstep((p - 0.085) / 0.03)).toFixed(3);
      }
      if (paneMap.projects) {
        var mp = p < 0.085 || p > 0.285 ? 0 : p < 0.115 ? smoothstep((p - 0.085) / 0.03)
          : p <= 0.255 ? 1 : 1 - smoothstep((p - 0.255) / 0.03);
        paneMap.projects.style.opacity = mp.toFixed(3);
      }
      if (paneMap['auto-warning']) {
        var maw = p < 0.275 || p > 0.555 ? 0 : p < 0.315 ? smoothstep((p - 0.275) / 0.04) * 0.48
          : p <= 0.52 ? 0.48 : (1 - smoothstep((p - 0.52) / 0.035)) * 0.48;
        paneMap['auto-warning'].style.opacity = maw.toFixed(3);
      }
      if (paneMap.pet) {
        paneMap.pet.style.opacity = (p < 0.68 ? 0 : p < 0.715 ? smoothstep((p - 0.68) / 0.035) : 1).toFixed(3);
      }
      if (paneMap.welcome) {
        paneMap.welcome.style.opacity = (p < 0.68 ? 0 : p < 0.715 ? smoothstep((p - 0.68) / 0.035) * 0.72 : 0.72).toFixed(3);
      }
      if (paneMap['settings-ses'] && p < 0.12) paneMap['settings-ses'].style.opacity = '0';
      return;
    }

    if (paneMap.panel) {
      paneMap.panel.style.opacity = (p < 0.095 ? 1 : p > 0.13 ? 0 : 1 - smoothstep((p - 0.095) / 0.035)).toFixed(3);
    }
    if (paneMap.projects) {
      var dp = p < 0.07 || p > 0.31 ? 0 : p < 0.105 ? smoothstep((p - 0.07) / 0.035)
        : p <= 0.275 ? 1 : 1 - smoothstep((p - 0.275) / 0.035);
      paneMap.projects.style.opacity = dp.toFixed(3);
    }
    if (paneMap['auto-warning']) {
      var daw = p < 0.27 || p > 0.555 ? 0 : p < 0.31 ? smoothstep((p - 0.27) / 0.04) * 0.72
        : p <= 0.52 ? 0.72 : (1 - smoothstep((p - 0.52) / 0.035)) * 0.72;
      paneMap['auto-warning'].style.opacity = daw.toFixed(3);
    }
    if (paneMap.pet) {
      paneMap.pet.style.opacity = (p < 0.67 ? 0 : p < 0.705 ? smoothstep((p - 0.67) / 0.035) : 1).toFixed(3);
    }
    if (paneMap.welcome && p >= 0.12) {
      paneMap.welcome.style.opacity = (p < 0.67 ? 0 : p < 0.705 ? smoothstep((p - 0.67) / 0.035) * 0.85 : 0.85).toFixed(3);
    }
  }

  function renderConstellation(p) {
    if (p <= 0.825) {
      if (inConstellation) clearConstellation();
      return;
    }
    var c = smoothstep((p - 0.825) / 0.105);
    inConstellation = true;
    root.classList.toggle('is-close', c > 0.25);

    if (paneMap['auto-warning']) paneMap['auto-warning'].style.opacity = '0';

    if (isMobile) {
      var mobIn = smoothstep((c - 0.15) / 0.85);
      setPaneOffset('panel', -263 * c, 3619 * c, -240 * c, mobIn * 0.24);
      setPaneOffset('approval', 248 * c, 1854 * c, -140 * c, mobIn * 0.28);
      setPaneOffset('pet', -167 * c, 1123 * c, -210 * c, lerp(1, 0.28, c));
      setPaneOffset('projects', 0, 0, 0, 0);
      setPaneOffset('settings-ses', 0, 0, 0, 0);
      setPaneOffset('welcome', 0, 0, 0, 0.72 * (1 - smoothstep(c * 1.6)));
      return;
    }

    setPaneOffset('panel', 781 * vwScale * c, -787 * c, -460 * c, c * 0.26);
    setPaneOffset('projects', -538 * vwScale * c, 611 * c, -780 * c, c * 0.22);
    setPaneOffset('approval', -1298 * vwScale * c, -48 * c, -180 * c, c * 0.30);
    setPaneOffset('settings-ses', 285 * vwScale * c, -417 * c, -60 * c, c * 0.24);
    setPaneOffset('pet', -509 * vwScale * c, 164 * c, -285 * c, lerp(1, 0.32, c));
    setPaneOffset('welcome', -580 * vwScale * c, 430 * c, -210 * c, lerp(0.85, 0.26, c));
  }

  function writeFinalCounters() {
    countersDone = true;
    statNodes.forEach(function (el) { el.textContent = el.getAttribute('data-count-to') + (el.getAttribute('data-count-suffix') || ''); });
  }

  function startCounters(now) {
    if (countersTriggered) return;
    countersTriggered = true;
    if (counterObserver) { counterObserver.disconnect(); counterObserver = null; }
    if (!isWorld || motionStopped) {
      writeFinalCounters();
      return;
    }
    counterStart = now || performance.now();
    scheduleTick();
  }

  function updateCounters(now) {
    if (!countersTriggered || countersDone) return false;
    var k = clamp((now - counterStart) / COUNTER_DURATION_MS, 0, 1), eased = 1 - Math.pow(1 - k, 3);
    statNodes.forEach(function (el) {
      el.textContent = Math.round((parseInt(el.getAttribute('data-count-to'), 10) || 0) * eased) + (el.getAttribute('data-count-suffix') || '');
    });
    if (k >= 1) { writeFinalCounters(); return false; }
    return true;
  }

  function renderFrame(p, now) {
    var cam = sampleCamera(p);
    var camX = isMobile ? cam[1] : cam[1] * vwScale;
    var mx = finePointer && !isMobile ? smoothMx * 5 : 0, my = finePointer && !isMobile ? smoothMy * 3 : 0;
    if (cameraEl) {
      cameraEl.style.transform = 'translate3d(' + (camX + mx).toFixed(1) + 'px,' + (cam[2] + my).toFixed(1) + 'px,' +
        cam[3].toFixed(1) + 'px) rotateX(' + cam[4].toFixed(2) + 'deg) rotateY(' + cam[5].toFixed(2) + 'deg)';
    }
    renderPanes(p);
    renderPeak(p);
    renderWaveform(p);
    renderConstellation(p);
    renderCopyOnly(p, now);
    return updateCounters(now);
  }

  function tick(now) {
    rafId = 0;
    if (!isWorld || motionStopped) return;
    var dt = lastFrameNow ? clamp(now - lastFrameNow, 4, 50) : 16.667;
    lastFrameNow = now;
    var baseDamp = isMobile ? DAMPING.mobile : DAMPING.desktop;
    var damp = 1 - Math.pow(1 - baseDamp, dt / 16.667);
    var mDamp = 1 - Math.pow(1 - 0.12, dt / 16.667);
    smoothP += (targetP - smoothP) * damp;
    smoothMx += (targetMx - smoothMx) * mDamp;
    smoothMy += (targetMy - smoothMy) * mDamp;
    var pDone = Math.abs(targetP - smoothP) < 0.0001;
    var mDone = Math.abs(targetMx - smoothMx) < 0.004 && Math.abs(targetMy - smoothMy) < 0.004;
    if (pDone) smoothP = targetP;
    if (mDone) { smoothMx = targetMx; smoothMy = targetMy; }
    var busy = renderFrame(smoothP, now);
    if (!pDone || !mDone || busy) rafId = requestAnimationFrame(tick);
    else lastFrameNow = 0;
  }

  function scheduleTick() {
    if (isWorld && !motionStopped && !rafId) {
      lastFrameNow = 0;
      rafId = requestAnimationFrame(tick);
    }
  }

  /* ---------- Passive Listeners, Waypoints & IntersectionObserver ---------- */

  window.addEventListener('scroll', function () {
    if (!isWorld) return;
    targetP = clamp(window.scrollY / maxScroll, 0, 1);
    if (motionStopped) renderCopyOnly(targetP, performance.now());
    else scheduleTick();
  }, { passive: true });

  window.addEventListener('resize', function () { measure(false); }, { passive: true });
  window.addEventListener('orientationchange', function () { measure(true); }, { passive: true });
  window.addEventListener('load', function () { measure(true); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { measure(true); });

  if (finePointer) {
    window.addEventListener('pointermove', function (e) {
      if (!isWorld || motionStopped || isMobile) return;
      targetMx = clamp((0.5 - e.clientX / Math.max(window.innerWidth, 1)) * 2, -1, 1);
      targetMy = clamp((0.5 - e.clientY / Math.max(window.innerHeight, 1)) * 2, -1, 1);
      scheduleTick();
    }, { passive: true });
  }

  $$('[data-wp], [data-wp-jump]').forEach(function (el) {
    el.addEventListener('click', function (e) {
      if (!isWorld) return;
      e.preventDefault();
      var idx = parseInt(el.getAttribute('data-wp') || el.getAttribute('data-wp-jump'), 10);
      if (isNaN(idx) || !scenes[idx]) return;
      window.scrollTo({ top: Math.round(WAYPOINTS[idx] * maxScroll), behavior: motionStopped ? 'auto' : 'smooth' });
      var h = scenes[idx].querySelector('h1, h2');
      if (h) h.focus({ preventScroll: true });
    });
  });

  function observeCounters() {
    if (!sentinelEl || !('IntersectionObserver' in window) || countersTriggered || counterObserver) return;
    counterObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting || countersTriggered) return;
        startCounters(performance.now());
      });
    }, { threshold: 0.01 });
    counterObserver.observe(sentinelEl);
  }

  if (reducedMQ && reducedMQ.addEventListener) {
    reducedMQ.addEventListener('change', function (e) {
      isWorld = !e.matches;
      root.classList.toggle('is-world', isWorld);
      if (!isWorld) {
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        root.style.removeProperty('--peak-desat');
        root.style.removeProperty('--vw-scale');
        mountWorldPanes(false);
        if (uiaFocusEl) {
          uiaFocusEl.style.left = '';
          uiaFocusEl.style.top = '';
          uiaFocusEl.style.width = '';
          uiaFocusEl.style.height = '';
          uiaFocusEl.style.opacity = '';
        }
        activeUia = 0;
        uiaItems.forEach(function (el, idx) { el.classList.toggle('is-current', idx === 0); });
        scenes.forEach(function (sc, i) {
          sc.style.opacity = '';
          sc.classList.remove('is-active', 'is-interactive');
          if (sceneBodies[i]) sceneBodies[i].style.removeProperty('--copy-ty');
        });
        writeFinalCounters();
      } else {
        mountWorldPanes(true); measure(true); observeCounters();
        if (renderFrame(smoothP, performance.now())) scheduleTick();
      }
    });
  }

  langBtns.forEach(function (b) { b.addEventListener('click', function () { applyLang(b.getAttribute('data-lang'), true); }); });
  applyLang(detectLang(), false);
  if (isWorld) {
    mountWorldPanes(true); measure(true); observeCounters(); smoothP = targetP;
    if (renderFrame(smoothP, performance.now())) scheduleTick();
  }
})();
