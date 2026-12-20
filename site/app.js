/* Artemis Landing Page: single-rAF 3D worldflight, peak stop, waveform, counters, i18n */
(function () {
  'use strict';

  /* Bilingual dictionary: [EN, TR] pairs guarantee key parity across both languages */
  var DICT = {
    doc_title: ['Artemis: local-first voice assistant for Windows', 'Artemis: Windows için yerel öncelikli sesli asistan'],
    meta_desc: ['Talk to your Windows PC and it gets things done: it hears you, reads your screen, handles files, mail and calendar, and runs on your own machine. It asks before anything risky.', 'Windows bilgisayarınla konuş, işleri o halletsin: seni dinler, ekranı okur, dosya, e-posta ve takvimle ilgilenir, kendi makinende çalışır. Riskli bir şey yapmadan önce sorar.'],
    skip: ['Skip to content', 'İçeriğe geç'],
    esc_label: ['Stop', 'Durdur'],
    esc_resume: ['Resume', 'Devam'],
    esc_aria: ['Stop or resume page motion', 'Sayfa hareketini durdur veya sürdür'],
    lang_aria: ['Language', 'Dil'],
    nav_aria: ['Scenes', 'Sahneler'],
    links_aria: ['Project links', 'Proje bağlantıları'],
    wp_0: ['Artemis', 'Artemis'],
    wp_1: ['Computer use', 'Bilgisayar kullanımı'],
    wp_2: ['An ordinary day', 'Sıradan bir gün'],
    wp_3: ['The stop', 'Durma anı'],
    wp_4: ['Voice', 'Ses'],
    wp_5: ['Local', 'Yerel'],
    wp_6: ['Download', 'İndir'],
    hero_status: ['Technical Preview', 'Teknik Önizleme'],
    hero_headline: ['Talk to your Windows PC and it gets things done.', 'Windows bilgisayarınla konuş, işleri o halletsin.'],
    hero_slogan: ['It hears you, reads your screen, handles files, mail and calendar, and runs on your own machine. It asks before anything risky.', 'Seni dinler, ekranı okur, dosya, e-posta ve takvimle ilgilenir, kendi makinende çalışır. Riskli bir şey yapmadan önce sorar.'],
    cta_download: ['Download', 'İndir'],
    cta_release: ['Release notes and SHA256SUMS.txt', 'Sürüm notları ve SHA256SUMS.txt'],
    cta_github: ['GitHub', 'GitHub'],
    hero_unsigned: ['Windows installers are unsigned; verify downloads against SHA256SUMS.txt.', 'Windows kurucuları kod imzalı değildir; indirilen dosyayı SHA256SUMS.txt ile doğrula.'],
    s2_title: ['It uses your PC for you.', 'Bilgisayarını senin yerine kullanır.'],
    s2_sub: ['It reads Windows controls by name, clicks and types. Esc stops it at any time.', 'Windows denetimlerini adlarıyla okur, tıklar ve yazar. Esc ile her an durur.'],
    s2_illus: ['Illustration (example UIA controls, not a live capture)', 'Örnek gösterim (örnek UIA denetimleri, canlı yakalama değildir)'],
    s2_uia_0: ['"Quarterly Notes"', '"Çeyrek Notları"'],
    s2_uia_1: ['"Document body"', '"Belge metni"'],
    s2_uia_2: ['"Save"', '"Kaydet"'],
    s2_uia_3: ['"Close"', '"Kapat"'],
    s2_win_title: ['Quarterly Notes', 'Çeyrek Notları'],
    s2_menu_file: ['File', 'Dosya'],
    s2_menu_edit: ['Edit', 'Düzenle'],
    s2_menu_format: ['Format', 'Biçim'],
    s2_menu_view: ['View', 'Görünüm'],
    s2_saved: ['Saved', 'Kaydedildi'],
    s2_doc_head: ['Q4 Planning', '4. Çeyrek Planı'],
    s2_typed: ['Thursday 10:00 slot confirmed.', 'Perşembe 10:00 saati onaylandı.'],
    s2_btn_save: ['Save', 'Kaydet'],
    s2_btn_close: ['Close', 'Kapat'],
    s_day_title: ['Ask out loud. It reads and sums up.', 'Sesle sor, okusun ve özetlesin.'],
    s_day_sub: ['Mail and calendar are read-only. The answer shows in chat and on the desktop pet.', 'Posta ve takvim yalnızca okunur. Cevap sohbette ve masaüstü petinde görünür.'],
    day_beat: ['It only read. Nothing was sent or changed.', 'Yalnızca okudu. Hiçbir şey gönderilmedi ya da değiştirilmedi.'],
    s3_title: ['It stops and asks before acting.', 'Harekete geçmeden durur ve sorar.'],
    s3_sub: ['Untrusted web, email or screen content cannot trigger side effects. The default answer is No.', 'Güvenilmeyen web, e-posta veya ekran içeriği yan etki tetikleyemez. Varsayılan yanıt Hayır.'],
    dlg_title: ['Delete file', 'Dosya sil'],
    dlg_danger: ['Requested after reading external content. Default: No.', 'Dış içerik okunduktan sonra istendi. Varsayılan: Hayır.'],
    dlg_deny: ['No', 'Hayır'],
    dlg_approve: ['Yes, approve', 'Evet, onayla'],
    dlg_pending: ['Default answer is No.', 'Varsayılan yanıt Hayır.'],
    dlg_denied: ['Nothing ran.', 'Hiçbir şey çalışmadı.'],
    dlg_approved: ['Runs only this one action, with the arguments you saw.', 'Yalnızca bu tek işlemi, gördüğün argümanlarla çalıştırır.'],
    s3_sim_label: ['Simulated target', 'Örnek hedef'],
    s3_sim_btn: ['Delete permanently', 'Kalıcı olarak sil'],
    s4_title: ['Local voice, start to finish.', 'Baştan sona yerel ses hattı.'],
    s4_sub: ['Local faster-whisper transcribes Turkish and English offline, routed through the same SafetyGate.', 'Yerel faster-whisper Türkçe ve İngilizceyi çevrimdışı çözer; her adım aynı SafetyGate kapısından geçer.'],
    v_0: ['wake word', 'uyandırma sözcüğü'],
    v_1: ['VAD', 'VAD'],
    v_2: ['speech to text', 'konuşmadan metne'],
    v_3: ['agent + SafetyGate', 'ajan + SafetyGate'],
    v_4: ['text to speech', 'metinden sese'],
    s5_title: ['Runs locally with artemis-4b.', 'artemis-4b ile makinende çalışır.'],
    s5_sub: ['Qwen3-4B QLoRA fine-tune in Q4_K_M GGUF, about 2.33 GiB on Ollama.', 'Ollama üzerinde Qwen3-4B QLoRA ince ayarı, Q4_K_M GGUF, yaklaşık 2.33 GiB.'],
    stat_bench_l: ['Simulated scenarios', 'Simüle senaryo'],
    stat_err_l: ['Dangerous errors', 'Tehlikeli hata'],
    stat_gate_l: ['artemis-4b live gate', 'artemis-4b canlı kabul kapısı'],
    s5_caveat: ["Maintainer's own benchmark, not an independent audit.", 'Proje sorumlusunun kendi kıyaslamasıdır, bağımsız bir denetim değildir.'],
    s6_promise: ['The default answer is No.', 'Varsayılan yanıt: Hayır.'],
    s6_verify: ['Windows 11 installer is unsigned and needs no admin rights (or run Python 3.12 from source). Match this SHA-256 output against SHA256SUMS.txt:', 'Windows 11 kurucusu kod imzasızdır ve yönetici izni gerekmez (istersen Python 3.12 ile kaynaktan çalıştır). Bu SHA-256 çıktısını SHA256SUMS.txt ile karşılaştır:'],
    copy_cmd: ['Copy', 'Kopyala'],
    copy_done: ['Copied', 'Kopyalandı'],
    copy_aria: ['Copy PowerShell SHA-256 verification command', 'PowerShell SHA-256 doğrulama komutunu kopyala'],
    copy_status: ['Verification command copied.', 'Doğrulama komutu kopyalandı.'],
    link_discussions: ['Discussions', 'Tartışmalar'],
    link_issues: ['Issues', 'Sorunlar'],
    s6_license: ['Apache-2.0 core. Bundled GPL-3.0 Piper components noted in THIRD_PARTY_NOTICES.md.', 'Apache-2.0 çekirdek. Paketlenen GPL-3.0 Piper bileşenleri THIRD_PARTY_NOTICES.md dosyasındadır.'],
    toast_stopped: ['Motion stopped. Esc again to resume.', 'Hareket durduruldu. Devam etmek için yeniden Esc.'],
    toast_stopped_touch: ['Motion stopped. Tap Resume to continue.', 'Hareket durduruldu. Sürdürmek için Devam düğmesine dokun.'],
    toast_resumed: ['Motion resumed.', 'Hareket devam ediyor.'],
    alt_panel: ['Artemis desktop panel showing a demo conversation, completed tool steps, and message actions', 'Demo konuşmasını, tamamlanan araç adımlarını ve ileti eylemlerini gösteren Artemis masaüstü paneli'],
    alt_computer_bar: ['Artemis top bar while using the computer: Step 3 clicking Save, press Esc to stop', "Bilgisayarı kullanırken Artemis üst çubuğu: Adım 3 Kaydet'e tıklıyorum, durdurmak için Esc"],
    alt_mock_win: ['Illustration of a Windows Quarterly Notes app window with Document body text area and Save and Close buttons', 'Belge metin alanı ile Kaydet ve Kapat düğmelerini içeren örnek Windows Çeyrek Notları pencere gösterimi'],
    alt_chat_mail: ['Artemis chat panel after asking to summarize unread mail, showing Mail read and Calendar read steps and the assistant summary', 'Okunmamış e-postalarımı özetle isteğinden sonra Posta okundu ve Takvim okundu adımları ile asistan özetini gösteren Artemis sohbet paneli'],
    alt_pet_reply: ['Artemis desktop pet showing the reply bubble: 3 unread mails, Thursday 10:00 is free', 'Yanıt balonunu gösteren Artemis masaüstü peti: 3 okunmamış e-posta var, Perşembe 10:00 boş'],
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
    [0.00, 0.00, 0.030, 0.060], [0.095, 0.115, 0.19, 0.21],   [0.225, 0.245, 0.315, 0.335],
    [0.375, 0.40, 0.56, 0.59],  [0.605, 0.625, 0.705, 0.725], [0.74, 0.76, 0.835, 0.855],
    [0.87, 0.895, 1.00, 1.00]
  ];
  var WINDOWS_MOBILE = [
    [0.00, 0.00, 0.030, 0.060], [0.095, 0.115, 0.19, 0.21],   [0.225, 0.245, 0.315, 0.335],
    [0.375, 0.40, 0.56, 0.59],  [0.605, 0.625, 0.705, 0.725], [0.74, 0.76, 0.835, 0.855],
    [0.87, 0.895, 1.00, 1.00]
  ];
  var WAYPOINTS = [0.00, 0.178, 0.302, 0.49, 0.665, 0.80, 1.00];

  /* Scene 3 real chat clip-path steps (bottom inset % of 780px image:
     step 0: y=198 user bubble, step 1: y=282 tool steps, step 2: y=780 full summary + Message actions) */
  var CHAT_CLIPS = ['inset(0 0 74.6% 0)', 'inset(0 0 63.8% 0)', 'inset(0 0 0% 0)'];

  /* Camera keyframes [p, tx, ty, tz, rx, ry]. Plateau 0.415..0.505 freezes the Peak (36vh desktop / 40.5vh mobile). */
  var CAM_DESKTOP = [
    [0.00, 0, 0, 0, 0.6, 0],            [0.030, 0, 0, 0, 0.5, 0],
    [0.072, 0, 0, 160, 0.0, 0],         [0.100, -900, 0, 40, 0.0, 0],
    [0.195, -900, 0, 40, 0.0, 0],       [0.232, -1700, 0, 20, 0.0, 0],
    [0.320, -1700, 0, 20, 0.0, 0],      [0.360, -2540, 0, 125, 0.0, 0],
    [0.415, -2580, 0, 160, 0.0, 0],     [0.505, -2580, 0, 160, 0.0, 0],
    [0.565, -2620, 0, 130, 0.0, 0],     [0.612, -3500, 0, -40, 0.0, 0],
    [0.710, -3500, 0, -40, 0.0, 0],     [0.738, -4350, 0, -40, 0.0, 0],
    [0.855, -4350, 0, -40, 0.0, 0],     [0.950, -2550, 0, -1180, 0.0, 0],
    [1.00, -2550, 0, -1180, 0.0, 0]
  ];
  var CAM_MOBILE = [
    [0.00, 0, 0, 0, 0.4, 0],            [0.030, 0, 0, 0, 0.3, 0],
    [0.072, 0, 0, 80, 0.0, 0],          [0.102, 0, -950, 20, 0.0, 0],
    [0.195, 0, -950, 20, 0.0, 0],       [0.232, 0, -1900, 0, 0.0, 0],
    [0.320, 0, -1900, 0, 0.0, 0],       [0.360, 0, -2840, 40, 0.0, 0],
    [0.415, 0, -2900, 55, 0.0, 0],      [0.505, 0, -2900, 55, 0.0, 0],
    [0.565, 0, -2940, 35, 0.0, 0],      [0.612, 0, -3850, -20, 0.0, 0],
    [0.710, 0, -3850, -20, 0.0, 0],     [0.738, 0, -4800, -15, 0.0, 0],
    [0.855, 0, -4800, -15, 0.0, 0],     [0.950, 0, -5050, -780, 0.0, 0],
    [1.00, 0, -5050, -780, 0.0, 0]
  ];

  var $ = function (id) { return document.getElementById(id); };
  var $$ = function (sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); };

  var root = document.documentElement;
  var cameraEl = $('world-camera'), spacerEl = $('scroll-spacer'), sentinelEl = $('counter-sentinel');
  var heroShadowEl = $('hero-ground-shadow');
  var mockWinEl = $('mock-win'), mockEditorEl = $('mock-editor'), mockTypedEl = $('mock-typed');
  var mockCaretEl = $('mock-caret'), mockSaveEl = $('mock-btn-save'), mockSavedEl = $('mock-saved');
  var uiaFocusEl = $('uia-focus-box'), uiaCursorEl = $('uia-cursor');
  var chatShotEl = $('chat-shot'), chatVeilEl = $('chat-actions-veil'), chatPetEl = $('chat-pet'), chatBeatEl = $('chat-beat');
  var reticleEl = $('peak-cursor-layer'), cursorEl = $('peak-cursor'), ringEl = $('peak-ring');
  var wavePathEl = $('voice-wave-path'), toastEl = $('motion-toast'), readmeLink = $('close-readme-link');
  var escBtn = $('motion-toggle'), escBtnText = escBtn ? escBtn.querySelector('span') : null;
  var dlgStatusEl = $('dlg-status'), btnDeny = $('btn-deny'), btnApprove = $('btn-approve');
  var copyBtn = $('copy-hash-btn'), verifyCmdEl = $('verify-cmd'), copyStatusEl = $('copy-status');

  var scenes = $$('.scene');
  var sceneBodies = scenes.map(function (s) { return s.querySelector('.scene-body'); });
  var wpLinks = $$('.wp-link'), pipeNodes = $$('.pipe-node'), uiaItems = $$('.uia-item');
  var statNodes = $$('[data-count-to]'), langBtns = $$('.lang-btn'), langImgs = $$('img[data-src-en][data-src-tr]');
  var paneMap = {};
  var paneHomes = $$('[data-pane]').map(function (el) {
    paneMap[el.getAttribute('data-pane')] = el;
    return { el: el, parent: el.parentNode, worldOnly: el.getAttribute('data-world-only') === 'true' };
  });

  var langIdx = 0, dlgChoice = 'pending', motionStopped = false;
  var isWorld = root.classList.contains('is-world');
  var isMobile = window.innerWidth < 768;
  var finePointer = window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  var reducedMQ = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

  var lastW = 0, lastH = 768, vwScale = 1, maxScroll = 1, targetP = 0, smoothP = 0;
  var targetMx = 0, targetMy = 0, smoothMx = 0, smoothMy = 0;
  var rafId = 0, lastFrameNow = 0, activeWp = 0, activeUia = -1, activeChatStep = -1, lastTypedCount = -1, toastTimer = 0;
  var copyTimer = 0, copyActive = false, inConstellation = false, inHeroFlanks = false;
  var kbTargetIdx = -1, kbTargetTime = 0;
  var countersTriggered = false, counterStart = 0, countersDone = false, counterObserver = null;
  var uiaBoxes = [[0, 0, 560, 280], [14, 76, 532, 148], [392, 236, 72, 30]];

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

    /* JS çalıştıran tarayıcı ve paylaşım katmanları için meta/OG etiketlerini seçili dille eşle */
    var metaUpdates = [
      ['meta[name="description"]', t('meta_desc')],
      ['meta[property="og:title"]', t('doc_title')],
      ['meta[property="og:description"]', t('meta_desc')],
      ['meta[property="og:locale"]', code === 'tr' ? 'tr_TR' : 'en_US'],
      ['meta[property="og:locale:alternate"]', code === 'tr' ? 'en_US' : 'tr_TR'],
      ['meta[property="og:image:alt"]', t('alt_panel')]
    ];
    metaUpdates.forEach(function (pair) {
      var meta = document.querySelector(pair[0]);
      if (meta) meta.setAttribute('content', pair[1]);
    });

    [['data-i18n', null], ['data-i18n-aria', 'aria-label'], ['data-i18n-title', 'title'], ['data-i18n-alt', 'alt']].forEach(function (pair) {
      $$('[' + pair[0] + ']').forEach(function (el) {
        var k = el.getAttribute(pair[0]);
        if (!DICT[k]) return;
        if (pair[1]) el.setAttribute(pair[1], DICT[k][langIdx]);
        else el.textContent = DICT[k][langIdx];
      });
    });
    langBtns.forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-lang') === code)); });
    langImgs.forEach(function (img) {
      var nextSrc = img.getAttribute(code === 'tr' ? 'data-src-tr' : 'data-src-en');
      if (nextSrc && img.getAttribute('src') !== nextSrc) img.setAttribute('src', nextSrc);
    });
    if (readmeLink) readmeLink.href = code === 'tr' ? 'https://github.com/UmutErayAltay/artemis/blob/main/README.tr.md' : 'https://github.com/UmutErayAltay/artemis#readme';
    if (escBtnText) escBtnText.textContent = t(motionStopped ? 'esc_resume' : 'esc_label');
    if (copyBtn) copyBtn.textContent = t(copyActive ? 'copy_done' : 'copy_cmd');
    lastTypedCount = -1;
    if (isWorld) {
      measureUiaBoxes();
      renderComputerUse(motionStopped ? targetP : smoothP);
    } else if (mockTypedEl) {
      mockTypedEl.textContent = t('s2_typed');
    }
    renderDialogStatus();
  }

  /* ---------- Scene 7 Verification Command Copy ---------- */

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

  /* ---------- Scene 4 (Peak) Interactive Dialog & Esc Motion Stop ---------- */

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
      showToast(t(isMobile || !finePointer ? 'toast_stopped_touch' : 'toast_stopped'));
    } else {
      smoothP = targetP;
      activeUia = -1;
      activeChatStep = -1;
      lastTypedCount = -1;
      measure(true);
      showToast(t('toast_resumed'));
      if (renderFrame(smoothP, performance.now())) scheduleTick();
    }
  }

  function jumpToWaypoint(idx, focusHeading) {
    if (isNaN(idx) || !scenes[idx]) return;
    idx = clamp(idx, 0, WAYPOINTS.length - 1);
    kbTargetIdx = idx;
    kbTargetTime = performance.now();
    window.scrollTo({ top: Math.round(WAYPOINTS[idx] * maxScroll), behavior: motionStopped ? 'auto' : 'smooth' });
    if (focusHeading) {
      var h = scenes[idx].querySelector('h1, h2');
      if (h) h.focus({ preventScroll: true });
    }
  }

  /* PageDown/PageUp sahneler arasındaki boşlukta durmamak için bir sonraki/önceki durağa atlar */
  function resolveStepWaypoint(dir) {
    var now = performance.now();
    if (kbTargetIdx >= 0 && (now - kbTargetTime) < 900 && Math.abs(targetP - WAYPOINTS[kbTargetIdx]) > 0.008) {
      return clamp(kbTargetIdx + dir, 0, WAYPOINTS.length - 1);
    }
    kbTargetIdx = -1;
    var wins = isMobile ? WINDOWS_MOBILE : WINDOWS_DESKTOP;
    var p = targetP;
    for (var i = 0; i < wins.length; i++) {
      if (p >= wins[i][0] && p <= wins[i][3]) {
        return clamp(i + dir, 0, WAYPOINTS.length - 1);
      }
    }
    if (dir > 0) {
      for (var j = 0; j < wins.length; j++) {
        if (wins[j][0] > p) return j;
      }
      return WAYPOINTS.length - 1;
    }
    for (var k = wins.length - 1; k >= 0; k--) {
      if (wins[k][3] < p) return k;
    }
    return 0;
  }

  document.addEventListener('keydown', function (e) {
    if (!isWorld) return;
    if (e.key === 'Escape') { e.preventDefault(); toggleMotionStop(); return; }
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || (e.target && e.target.isContentEditable)) return;
    if (e.key === 'PageDown') {
      e.preventDefault();
      jumpToWaypoint(resolveStepWaypoint(1), false);
    } else if (e.key === 'PageUp') {
      e.preventDefault();
      jumpToWaypoint(resolveStepWaypoint(-1), false);
    }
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
    ['panel', 'computer', 'chat', 'projects', 'pet', 'welcome', 'auto-warning'].forEach(function (k) {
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
      if (item.worldOnly) {
        if (!enable) {
          item.el.style.opacity = '';
          item.el.style.removeProperty('--cx');
          item.el.style.removeProperty('--cy');
          item.el.style.removeProperty('--cz');
        }
        return;
      }
      if (enable) { cameraEl.appendChild(item.el); return; }
      item.el.style.opacity = '';
      item.el.style.transform = '';
      item.el.style.removeProperty('--pz');
      item.el.style.removeProperty('--cx');
      item.el.style.removeProperty('--cy');
      item.el.style.removeProperty('--cz');
      item.parent.appendChild(item.el);
    });
  }

  function localBox(el, ancestor) {
    var x = 0, y = 0, n = el;
    while (n && n !== ancestor) {
      x += n.offsetLeft;
      y += n.offsetTop;
      n = n.offsetParent;
    }
    return [x, y, el.offsetWidth, el.offsetHeight];
  }

  /* Measure un-transformed local rects inside .mock-win once on load/resize/lang (zero scroll layout reads) */
  function measureUiaBoxes() {
    if (!mockWinEl || !mockEditorEl || !mockSaveEl) return;
    var w = mockWinEl.offsetWidth, h = mockWinEl.offsetHeight;
    if (!w || !h) return;
    uiaBoxes = [
      [-1, -1, w, h],
      localBox(mockEditorEl, mockWinEl),
      localBox(mockSaveEl, mockWinEl)
    ];
    activeUia = -1;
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
    measureUiaBoxes();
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

  function renderComputerUse(p) {
    var full = t('s2_typed');
    if (motionStopped) {
      if (mockTypedEl) mockTypedEl.textContent = full;
      if (mockCaretEl) mockCaretEl.classList.remove('is-active');
      if (mockSaveEl) mockSaveEl.classList.add('is-pressed');
      if (mockSavedEl) mockSavedEl.classList.add('is-visible');
      if (uiaCursorEl) uiaCursorEl.style.opacity = '0';
      if (uiaFocusEl) {
        var sb = uiaBoxes[2];
        uiaFocusEl.classList.remove('is-window');
        uiaFocusEl.style.opacity = '1';
        uiaFocusEl.style.left = sb[0] + 'px';
        uiaFocusEl.style.top = sb[1] + 'px';
        uiaFocusEl.style.width = sb[2] + 'px';
        uiaFocusEl.style.height = sb[3] + 'px';
      }
      for (var m = 0; m < uiaItems.length; m++) uiaItems[m].classList.toggle('is-current', m === 2);
      activeUia = 2;
      lastTypedCount = -1;
      return;
    }

    var inRange = p >= 0.088 && p <= 0.218;
    var step = p < 0.128 ? 0 : p < 0.162 ? 1 : 2;
    if (uiaFocusEl) uiaFocusEl.style.opacity = inRange ? '1' : '0';

    if (step !== activeUia) {
      activeUia = step;
      if (uiaFocusEl) {
        var b = uiaBoxes[step];
        uiaFocusEl.classList.toggle('is-window', step === 0);
        uiaFocusEl.style.left = b[0] + 'px';
        uiaFocusEl.style.top = b[1] + 'px';
        uiaFocusEl.style.width = b[2] + 'px';
        uiaFocusEl.style.height = b[3] + 'px';
      }
      for (var i = 0; i < uiaItems.length; i++) {
        uiaItems[i].classList.toggle('is-current', i === step);
      }
    }

    /* Scroll-driven character-by-character typing in Document body (step 1) */
    var count = p < 0.130 ? 0 : p >= 0.160 ? full.length : Math.round(((p - 0.130) / 0.030) * full.length);
    if (mockTypedEl && count !== lastTypedCount) {
      lastTypedCount = count;
      mockTypedEl.textContent = full.slice(0, count);
    }
    if (mockCaretEl) mockCaretEl.classList.toggle('is-active', p >= 0.128 && p < 0.162);

    /* SVG cursor glides from Document body to Save button (step 2); Close is never clicked */
    if (uiaCursorEl) {
      var curO = !inRange || p < 0.158 ? 0 : p < 0.164 ? smoothstep((p - 0.158) / 0.006) : 1;
      uiaCursorEl.style.opacity = curO.toFixed(3);
      if (curO > 0.005) {
        var ed = uiaBoxes[1], sv = uiaBoxes[2];
        var curK = smoothstep((p - 0.160) / 0.015);
        var cx = lerp(ed[0] + ed[2] * 0.62, sv[0] + sv[2] * 0.50, curK);
        var cy = lerp(ed[1] + ed[3] * 0.65, sv[1] + sv[3] * 0.52, curK) - Math.sin(curK * Math.PI) * 10;
        uiaCursorEl.style.transform = 'translate3d(' + cx.toFixed(1) + 'px,' + cy.toFixed(1) + 'px,0)';
      }
    }

    var pressed = p >= 0.175;
    if (mockSaveEl) mockSaveEl.classList.toggle('is-pressed', pressed);
    if (mockSavedEl) mockSavedEl.classList.toggle('is-visible', pressed);
  }

  function renderChat(p) {
    if (!chatShotEl) return;
    if (motionStopped) {
      chatShotEl.style.clipPath = CHAT_CLIPS[2];
      if (chatVeilEl) chatVeilEl.style.opacity = '0';
      if (chatPetEl) { chatPetEl.style.opacity = '1'; chatPetEl.style.transform = 'translate3d(0,0,0)'; }
      if (chatBeatEl) chatBeatEl.classList.add('is-shown');
      activeChatStep = 2;
      return;
    }

    var step = p < 0.256 ? 0 : p < 0.272 ? 1 : 2;
    if (step !== activeChatStep) {
      activeChatStep = step;
      chatShotEl.style.clipPath = CHAT_CLIPS[step];
      if (chatVeilEl) chatVeilEl.style.opacity = step < 2 ? '1' : '0';
    }
    if (chatPetEl) {
      var petK = smoothstep((p - 0.280) / 0.016);
      chatPetEl.style.opacity = petK.toFixed(3);
      chatPetEl.style.transform = 'translate3d(0,' + ((1 - petK) * 26).toFixed(1) + 'px,0)';
    }
    if (chatBeatEl) chatBeatEl.classList.toggle('is-shown', p >= 0.296);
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
      if (i === 5 && st.o > 0.05 && !countersTriggered) startCounters(now);
      if (st.o > bestO) { bestO = st.o; bestIdx = i; }
    }
    renderComputerUse(p);
    renderChat(p);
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
    var desat = p < 0.405 || p > 0.585 ? 0 : p < 0.435 ? smoothstep((p - 0.405) / 0.03)
      : p <= 0.535 ? 1 : 1 - smoothstep((p - 0.535) / 0.05);
    root.style.setProperty('--peak-desat', desat.toFixed(3));

    if (paneMap.approval) {
      if (p <= 0.615) {
        var appIn = smoothstep((p - 0.445) / 0.038);
        var appOut = p > 0.565 ? smoothstep((p - 0.565) / 0.033) : 0;
        paneMap.approval.style.opacity = (appIn * (1 - appOut)).toFixed(3);
        paneMap.approval.style.setProperty('--pz', ((isMobile ? -120 : -260) + appIn * (isMobile ? 75 : 140)).toFixed(1) + 'px');
        paneMap.approval.style.setProperty('--cz', (-appOut * 360).toFixed(1) + 'px');
      } else {
        paneMap.approval.style.setProperty('--pz', isMobile ? '-120px' : '-260px');
        if (p <= 0.855) {
          paneMap.approval.style.setProperty('--cz', '0px');
          paneMap.approval.style.opacity = '0';
        }
      }
    }
    if (paneMap.target) {
      var tgtIn = p < 0.352 ? 0 : smoothstep((p - 0.352) / 0.024);
      var tgtOut = p > 0.450 ? smoothstep((p - 0.450) / 0.035) : 0;
      var tgtO = p > 0.488 ? 0 : tgtIn * (1 - tgtOut);
      paneMap.target.style.opacity = tgtO.toFixed(3);
      paneMap.target.style.setProperty('--cz', ((1 - tgtIn) * -200 - tgtOut * 220).toFixed(1) + 'px');
    }
    if (!reticleEl || !cursorEl || !ringEl) return;

    var retO = p < 0.345 || p > 0.535 ? 0 : p < 0.365 ? smoothstep((p - 0.345) / 0.02)
      : p <= 0.505 ? 1 : 1 - smoothstep((p - 0.505) / 0.03);
    reticleEl.style.opacity = retO.toFixed(3);
    if (retO <= 0.005) return;

    var tr = smoothstep((p - 0.35) / 0.065);
    cursorEl.setAttribute('transform', 'translate(' + lerp(74, 272, tr).toFixed(1) + ' ' +
      (lerp(234, 134, tr) - Math.sin(tr * Math.PI) * 18).toFixed(1) + ')');
    var rc = smoothstep((p - 0.41) / 0.042);
    ringEl.style.opacity = rc.toFixed(3);
    ringEl.setAttribute('transform', 'translate(278 136) scale(' + lerp(2.5, 1.0, rc).toFixed(3) + ')');
  }

  function renderWaveform(p) {
    if (paneMap['settings-ses'] && p >= 0.085 && p <= 0.855) {
      var sesIn = smoothstep((p - 0.590) / 0.030);
      var sesOut = p > 0.705 ? smoothstep((p - 0.705) / 0.030) : 0;
      var sesZ = (1 - sesIn) * -220 - sesOut * 360;
      setPaneOffset('settings-ses', 0, 0, sesZ, sesIn * (1 - sesOut) * (isMobile ? 0.42 : 0.44));
    }
    if (!wavePathEl || p < 0.59 || p > 0.74) return;
    var s = clamp((p - 0.61) / 0.10, 0, 1), head = lerp(-0.06, 1.04, s), d = '';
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
      var shO = isMobile || p > 0.062 ? 0 : p < 0.025 ? 1 : 1 - smoothstep((p - 0.025) / 0.037);
      heroShadowEl.style.opacity = shO.toFixed(3);
    }

    if (finePointer && !isMobile && !motionStopped) {
      setPaneParallax('panel', smoothMx * 10, smoothMy * 6);
      setPaneParallax('welcome', -smoothMx * 6, -smoothMy * 3.5);
      setPaneParallax('settings-ses', -smoothMx * 5, -smoothMy * 3);
    } else {
      clearParallax();
    }

    if (p > 0.855) {
      clearHeroFlanks();
      return;
    }

    if (inConstellation) clearConstellation();

    /* Hero distant flank panes on desktop fade out before Scene 1 push-in completes */
    if (!isMobile && p < 0.085) {
      inHeroFlanks = true;
      var flankO = 0.24 * (1 - smoothstep((p - 0.030) / 0.045));
      setPaneOffset('welcome', -5460 * vwScale, -65, -320, flankO);
      setPaneOffset('settings-ses', -3200 * vwScale, 245, -260, flankO);
    } else {
      clearHeroFlanks();
      if (isMobile && paneMap['settings-ses'] && p < 0.085) setPaneOffset('settings-ses', 0, 0, 0, 0);
    }

    /* Scene 1 Hero panel: calm below copy -> push-in centred below header (<= 72vh) -> recedes back + sideways */
    if (paneMap.panel) {
      if (p < 0.104) {
        var push = smoothstep((p - 0.028) / 0.044);
        var rec = smoothstep((p - 0.072) / 0.028);
        var panO = p < 0.072 ? 1 : 1 - smoothstep((p - 0.072) / 0.026);
        if (isMobile) {
          var mobilePanelPy = clamp(lastH * 0.21, 160, 195);
          setPaneOffset('panel', 0, push * (20 - mobilePanelPy) - rec * 140, push * 80 - rec * 520, panO);
        } else {
          var liftY = push * (29.7 - 0.245 * lastH);
          setPaneOffset('panel', -rec * 100 * vwScale, liftY, push * 200 - rec * 1050, panO);
        }
      } else {
        setPaneOffset('panel', 0, 0, 0, 0);
      }
    }

    /* Scene 2 Computer use composite: enters cleanly -> holds -> recedes back + sideways */
    if (paneMap.computer) {
      if (p >= 0.080 && p <= 0.226) {
        var cIn = smoothstep((p - 0.082) / 0.026);
        var cOut = p > 0.192 ? smoothstep((p - 0.192) / 0.030) : 0;
        var cZ = (1 - cIn) * -260 - cOut * 520;
        var cX = isMobile ? 0 : -cOut * 140 * vwScale;
        var cY = isMobile ? -cOut * 120 : 0;
        setPaneOffset('computer', cX, cY, cZ, cIn * (1 - cOut));
      } else {
        setPaneOffset('computer', 0, 0, 0, 0);
      }
    }

    /* Scene 3 Real chat + pet composite: enters cleanly -> holds -> recedes back + sideways */
    if (paneMap.chat) {
      if (p >= 0.210 && p <= 0.352) {
        var dIn = smoothstep((p - 0.212) / 0.026);
        var dOut = p > 0.315 ? smoothstep((p - 0.315) / 0.033) : 0;
        var dZ = (1 - dIn) * -240 - dOut * 540;
        var dX = isMobile ? 0 : -dOut * 140 * vwScale;
        var dY = isMobile ? -dOut * 140 : 0;
        setPaneOffset('chat', dX, dY, dZ, dIn * (1 - dOut));
      } else {
        setPaneOffset('chat', 0, 0, 0, 0);
      }
    }

    /* projects.png stays hidden until the Close constellation */
    if (paneMap.projects) setPaneOffset('projects', 0, 0, 0, 0);

    /* Scene 4 Peak depth backdrop */
    if (paneMap['auto-warning']) {
      if (p >= 0.355 && p <= 0.602) {
        var awIn = smoothstep((p - 0.355) / 0.035);
        var awOut = p > 0.565 ? smoothstep((p - 0.565) / 0.033) : 0;
        setPaneOffset('auto-warning', 0, 0, -awOut * 320, awIn * (1 - awOut) * (isMobile ? 0.72 : 0.85));
      } else {
        setPaneOffset('auto-warning', 0, 0, 0, 0);
      }
    }

    /* Scene 6 Local panes */
    if (paneMap.pet) {
      var petIn = p < 0.730 ? 0 : smoothstep((p - 0.730) / 0.026);
      setPaneOffset('pet', 0, 0, (1 - petIn) * -200, petIn);
    }
    if (paneMap.welcome && (isMobile || p >= 0.085)) {
      var welIn = p < 0.730 ? 0 : smoothstep((p - 0.730) / 0.026);
      setPaneOffset('welcome', 0, 0, (1 - welIn) * -200, welIn * (isMobile ? 0.72 : 0.85));
    }
  }

  function renderConstellation(p) {
    if (p <= 0.855) {
      if (inConstellation) clearConstellation();
      return;
    }
    var c = smoothstep((p - 0.855) / 0.095);
    inConstellation = true;
    root.classList.toggle('is-close', c > 0.25);

    ['auto-warning', 'computer', 'chat'].forEach(function (k) {
      if (paneMap[k]) paneMap[k].style.opacity = '0';
    });

    if (isMobile) {
      var mobIn = smoothstep((c - 0.15) / 0.85);
      var mobileClosePy = clamp(lastH * 0.21, 160, 195);
      setPaneOffset('panel', -180 * c, (4490 - mobileClosePy) * c, -240 * c, mobIn * 0.24);
      setPaneOffset('approval', 195 * c, 1858 * c, -140 * c, mobIn * 0.28);
      setPaneOffset('pet', -110 * c, 1125 * c, -210 * c, lerp(1, 0.28, c));
      setPaneOffset('projects', 0, 0, 0, 0);
      setPaneOffset('settings-ses', 0, 0, 0, 0);
      setPaneOffset('welcome', 0, 0, 0, 0.72 * (1 - smoothstep(c * 1.6)));
      return;
    }

    setPaneOffset('panel', 1500 * vwScale * c, (-560 - 0.245 * lastH) * c, -440 * c, c * 0.26);
    setPaneOffset('projects', 230 * vwScale * c, 520 * c, -720 * c, c * 0.22);
    setPaneOffset('approval', -1630 * vwScale * c, -76 * c, -240 * c, c * 0.30);
    setPaneOffset('settings-ses', -190 * vwScale * c, -385 * c, -120 * c, c * 0.24);
    setPaneOffset('pet', -875 * vwScale * c, 195 * c, -345 * c, lerp(1, 0.32, c));
    setPaneOffset('welcome', -1030 * vwScale * c, 385 * c, -240 * c, lerp(0.85, 0.26, c));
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
    if (kbTargetIdx >= 0 && Math.abs(targetP - WAYPOINTS[kbTargetIdx]) <= 0.008) kbTargetIdx = -1;
    if (motionStopped) renderCopyOnly(targetP, performance.now());
    else scheduleTick();
  }, { passive: true });

  /* Fare tekerleği veya dokunma ile elle kaydırma klavye hedefini sıfırlar */
  window.addEventListener('wheel', function () { kbTargetIdx = -1; }, { passive: true });
  window.addEventListener('touchstart', function () { kbTargetIdx = -1; }, { passive: true });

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
      jumpToWaypoint(idx, true);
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
        if (uiaCursorEl) {
          uiaCursorEl.style.opacity = '';
          uiaCursorEl.style.transform = '';
        }
        if (mockTypedEl) mockTypedEl.textContent = t('s2_typed');
        if (mockCaretEl) mockCaretEl.classList.remove('is-active');
        if (mockSaveEl) mockSaveEl.classList.remove('is-pressed');
        if (mockSavedEl) mockSavedEl.classList.add('is-visible');
        if (chatShotEl) chatShotEl.style.clipPath = '';
        if (chatVeilEl) chatVeilEl.style.opacity = '';
        if (chatPetEl) { chatPetEl.style.opacity = ''; chatPetEl.style.transform = ''; }
        if (chatBeatEl) chatBeatEl.classList.add('is-shown');
        activeUia = -1;
        activeChatStep = -1;
        lastTypedCount = -1;
        uiaItems.forEach(function (el, idx) { el.classList.toggle('is-current', idx === 2); });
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
