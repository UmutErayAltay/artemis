"""Ayarlar > Bağlantılar ve Modeller sayfasının yerleşimi (ProviderSection'dan ayrıldı).

Üç kutu: modeller, model ekle, bağlantılar. Davranış ProviderSection'dadır; burası yalnız
widget'ları kurar ve `section` üzerindeki alanlara bağlar.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from artemis.brain.local_model_installer import (
    ARTEMIS_VLM_4B_MODEL_NAME,
    install_artemis_vlm_4b,
)
from artemis.channels.desktop.form_kit import (
    _HeightForWidthBox,
    button_row,
    divider,
    field,
    group,
    meta_label,
)
from artemis.channels.desktop.local_model_box import LocalModelBox
from artemis.channels.desktop.page_kit import AutoHideLabel, SettingsTabWidget
from artemis.channels.desktop.provider_helpers import model_kind
from artemis.channels.desktop.retranslate import set_i18n_context
from artemis.channels.desktop.widgets import with_help
from artemis.i18n import t

if TYPE_CHECKING:
    from artemis.channels.desktop.provider_section import ProviderSection

# (görünen ad, önerilen kimlik, adres, anahtar gerekli mi)
PRESETS: tuple[tuple[str, str, str, bool], ...] = (
    ("Özel uç / yerel proxy", "", "", True),
    ("OpenRouter", "openrouter", "https://openrouter.ai/api/v1", True),
    ("OpenAI", "openai", "https://api.openai.com/v1", True),
    ("Google Gemini", "gemini", "https://generativelanguage.googleapis.com/v1beta/openai", True),
    ("Anthropic (Claude)", "claude", "https://api.anthropic.com/v1", True),
    ("DeepSeek", "deepseek", "https://api.deepseek.com/v1", True),
    ("Z.ai GLM", "zai", "https://api.z.ai/api/paas/v4", True),
    ("Groq", "groq", "https://api.groq.com/openai/v1", True),
    ("xAI (Grok)", "xai", "https://api.x.ai/v1", True),
    ("Mistral", "mistral", "https://api.mistral.ai/v1", True),
    ("LM Studio", "lmstudio", "http://127.0.0.1:1234/v1", False),
    ("Ollama", "ollama", "http://127.0.0.1:11434/v1", False),
)

FORM_MAX_WIDTH = 720  # Model ekle / Bağlantılar formu; öteki ayar sayfalarıyla aynı
PARALLEL_TEST = 4
PARALLEL_CHOICES: tuple[int, ...] = (2, 3, 4, 6, 8)

_SORTS = (
    ("Eklenme sırası", "added"),
    ("Başarı", "score"),
    ("Bağlantı", "connection"),
    ("Rol", "role"),
    ("Ad", "name"),
)


# Rol anahtarı -> (ad, kapatınca, açınca) durum metni.
ROLE_TEXTS = {
    "hard_model": (
        "Zor işler", "Zor işler modeli kapatıldı; her tur beyin modeliyle çalışır.",
        "Zor işler modeli: {alias}. Çok adımlı ve planlama isteyen turlar bunu kullanır.",
    ),
    "fallback_model": (
        "Arıza yedeği", "Arıza yedeği kapatıldı; beyin modeli yanıt vermezse tur hata ile biter.",
        "Arıza yedeği: {alias}. Beyin modeli kotaya takılır ya da yanıt vermezse Artemis bununla "
        "sürer.",
    ),
    "computer_use": (
        "Bilgisayar kullanımı", "Bilgisayar kullanımı modeli kapatıldı; beyin modeli kullanılır.",
        "Bilgisayar kullanımı modeli: {alias}.",
    ),
}


def build_provider_tabs(section: ProviderSection, layout: QVBoxLayout) -> None:
    """Sağlayıcı sayfasını üstte özet, ortada 2 sekme, altta durum satırı olarak kurar."""
    section.banner = QLabel()  # "Beyin: ..." satırı veya sağlayıcı sorunu
    section.banner.setWordWrap(True)
    section.banner.setVisible(False)
    layout.addWidget(section.banner)

    section.tabs = SettingsTabWidget()
    layout.addWidget(section.tabs)

    models_tab = _HeightForWidthBox()
    models_layout = QVBoxLayout(models_tab)
    models_layout.setContentsMargins(0, 16, 0, 0)
    models_layout.setSpacing(24)
    build_models_box(section, models_layout)
    models_layout.addStretch(1)
    section.tabs.addTab(models_tab, t("Modeller ve Roller"))

    manage_tab = _HeightForWidthBox()
    manage_layout = QVBoxLayout(manage_tab)
    manage_layout.setContentsMargins(0, 16, 0, 0)
    manage_layout.setSpacing(24)
    section.local_model_box = LocalModelBox(demo=section._demo)
    section.local_model_box.setMaximumWidth(FORM_MAX_WIDTH)
    manage_layout.addWidget(section.local_model_box)
    section.screen_model_box = LocalModelBox(
        demo=section._demo,
        installer=install_artemis_vlm_4b,
        model=ARTEMIS_VLM_4B_MODEL_NAME,
        info=t(
            "Qwen3-VL-4B (LoRA, Apache-2.0, ~3.3 GB) — ekranı görüp tıklayan deneysel model. "
            "Ollama ile yerel ve ücretsiz çalışır, sohbet modelinin yerini almaz."
        ),
    )
    section.screen_model_box.setMaximumWidth(FORM_MAX_WIDTH)
    manage_layout.addWidget(section.screen_model_box)
    build_add_box(section, manage_layout)
    build_connections_box(section, manage_layout)
    manage_layout.addStretch(1)
    section.tabs.addTab(manage_tab, t("Model Ekle ve Bağlantılar"))

    section.status = AutoHideLabel()
    section.status.setObjectName("providerStatus")
    # Uzun yol/adres tek "sözcük" sayılıp sütunu genişletmesin (yatay kaydırma çıkmasın).
    section.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    layout.addWidget(section.status)


def _build_light_row(section: ProviderSection, chat_layout: QVBoxLayout) -> None:
    # ADR 0092: model başına hafif kip; seçim yalnız kullanıcı değiştirince (activated) bekletilir.
    section.light_combo = QComboBox()
    section.light_combo.setAccessibleName(t("Hafif model kipi"))
    for label, value in ((t("Otomatik"), None), (t("Açık"), True), (t("Kapalı"), False)):
        section.light_combo.addItem(label, value)
    section.light_combo.activated.connect(section._set_light_mode)
    field(chat_layout, t("Hafif model kipi"), section.light_combo, hint=t(
        "Her modelde seçilebilir. Açıkken istek önce niyete göre yönlendirilir, modele yalnız "
        "ilgili araçlar ve kısa bir istem gider. Otomatik: yerel ve :free modellerde açık, "
        "diğerlerinde kapalı."
    ))


def build_models_box(section: ProviderSection, layout: QVBoxLayout) -> None:
    model_box, models = group(
        t("Eklenen modeller"),
        t("Eklediğin modeller. Beyin olan model sohbetlere cevap verir."),
        divided=False,
    )
    layout.addWidget(model_box)
    if not hasattr(section, "banner"):
        section.banner = QLabel()
        section.banner.setWordWrap(True)
        section.banner.setVisible(False)
        models.addWidget(section.banner)
    section._test_settings = QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Artemis", "model_test"
    )
    # Süzme ve sıralama yalnız görünüm: config'teki model sırası değişmez.
    section.model_filter = QComboBox()
    section.model_filter.setAccessibleName(t("Modelleri süz"))
    for label, key in (
        (t("Tümü"), "all"),
        (t("Yazı"), "chat"),
        (t("Görsel"), "image"),
        (t("Ses", context="provider"), "speech"),
    ):
        section.model_filter.addItem(label, key)
    set_i18n_context(section.model_filter, "provider")
    saved_filter = section.model_filter.findData(section._test_settings.value("filter", "all"))
    section.model_filter.setCurrentIndex(max(saved_filter, 0))
    section.model_filter.currentIndexChanged.connect(section._filter_changed)
    section.filter_label = meta_label(t("Göster"))
    section.model_sort = QComboBox()
    section.model_sort.setAccessibleName(t("Modelleri sırala"))
    for label, key in _SORTS:
        section.model_sort.addItem(t(label), key)
    saved = section.model_sort.findData(section._test_settings.value("sort", "added"))
    section.model_sort.setCurrentIndex(max(saved, 0))
    section.model_sort.currentIndexChanged.connect(section._sort_changed)
    section.sort_label = meta_label(t("Sırala"))
    section.model_list = QListWidget()
    section.model_list.setAccessibleName(t("Eklenen modeller"))
    section.model_list.setVisible(False)  # reload() dolu olunca gösterir
    section.model_empty = meta_label(t("Henüz model eklenmedi. Aşağıdan bir model ekle."))
    # Roller: seçili modelin rolleri; işlemler mevcut _make_primary/_toggle_role yollarıdır.
    section.primary_button = QPushButton(t("Beyin"))
    section.primary_button.clicked.connect(section._make_primary)
    # Model kademesi: seçili model zor işler (çok adımlı, planlama) turlarını üstlenir.
    section.hard_button = QPushButton(t("Zor işler"))
    section.hard_button.clicked.connect(section._toggle_hard_role)
    # Arıza yedeği: beyin modeli kota/bağlantı/sunucu hatası verince tur bununla sürer.
    section.fallback_button = QPushButton(t("Yedek"))
    section.fallback_button.clicked.connect(section._toggle_fallback_role)
    section.computer_button = QPushButton(t("Bilgisayar"))
    section.computer_button.clicked.connect(section._toggle_computer_role)
    section.role_buttons = (
        section.primary_button, section.hard_button, section.fallback_button,
        section.computer_button,
    )
    for button in section.role_buttons:
        button.setCheckable(True)
        # Eylem reddedilirse (yazılamadı, resim modeli) işaret gerçek duruma döner.
        button.clicked.connect(section._sync_detail)
    section.primary_button.setToolTip(t("Sohbetlere bu model cevap verir."))
    section.primary_button.setAccessibleName(t("Beyin modeli yap"))
    section.hard_button.setAccessibleName(t("Zor işler modeli yap"))
    section.fallback_button.setAccessibleName(t("Arıza yedeği yap"))
    section.computer_button.setAccessibleName(t("Bilgisayar kullanımı modeli yap"))
    section._style_roles()
    section.remove_button = QPushButton(t("Modeli kaldır"))
    section.remove_button.setObjectName("danger")
    section.remove_button.setStyleSheet("border: none; background: transparent;")
    section.remove_button.clicked.connect(section._remove_model)
    # Test: tek düğme; çalışırken metni ve eylemi "Durdur"a döner.
    section.model_test_button = QPushButton(t("Test et"))
    section.model_test_button.clicked.connect(section._test_or_stop)
    section.parallel_test = QCheckBox(t("Paralel çalıştır"))
    section.parallel_test.setChecked(section._saved_parallel())
    section.parallel_count = QComboBox()
    section.parallel_count.setAccessibleName(t("Paralel test sayısı"))
    for count in PARALLEL_CHOICES:
        section.parallel_count.addItem(t("{count} test").format(count=count), count)
    idx = section.parallel_count.findData(section._saved_parallel_count())
    if idx < 0:
        idx = max(0, section.parallel_count.findData(PARALLEL_TEST))
    section.parallel_count.setCurrentIndex(idx)
    section.parallel_count.setEnabled(section.parallel_test.isChecked())
    section.parallel_test.toggled.connect(section._remember_parallel)
    section.parallel_count.currentIndexChanged.connect(section._remember_parallel_count)
    section._parallel_tip()
    section.retry_button = QPushButton(t("Kalanları yeniden dene"))
    section.retry_button.setToolTip(t("Kalan senaryoları aynı modelle bir kez daha çalıştırır."))
    section.retry_button.clicked.connect(section._retry_failed)
    section.retry_button.setVisible(False)
    section.test_list = QListWidget()
    section.test_list.setAccessibleName(t("Test senaryoları"))
    section.test_list.setMaximumHeight(160)
    section.test_list.setVisible(False)
    section.test_result = meta_label("")
    # Seçili model ayrıntısı: Rol, Test, kaldırma.
    section.detail = QFrame()
    section.detail.setObjectName("card")
    detail = QVBoxLayout(section.detail)
    detail.setContentsMargins(16, 16, 16, 16)
    detail.setSpacing(12)
    section.detail_title = QLabel()
    section.detail_title.setObjectName("sectionTitle")
    detail.addWidget(section.detail_title)
    section.chat_box = QWidget()
    chat_layout = QVBoxLayout(section.chat_box)
    chat_layout.setContentsMargins(0, 0, 0, 0)
    chat_layout.setSpacing(12)
    role_row = QHBoxLayout()
    role_row.setSpacing(8)
    for button in section.role_buttons:
        role_row.addWidget(button)
    role_row.addStretch(1)
    field(chat_layout, t("Rol"), role_row, help=t(
        "Beyin: sohbetlere bu model cevap verir. Zor işler: çok adımlı ve planlama isteyen "
        "turları bu model alır. Yedek: beyin kota, bağlantı ya da sunucu hatası verince tur "
        "bununla sürer. Bilgisayar: ekranı görüp tıklama bu modelle çalışır."
    ))
    _build_light_row(section, chat_layout)
    test_row = QHBoxLayout()
    test_row.setSpacing(12)
    test_row.addWidget(section.model_test_button)
    test_row.addWidget(section.parallel_test)
    test_row.addLayout(with_help(section.parallel_count, t(
        "Seçilen sayıda senaryo aynı anda çalışır; API modellerinde testi kısaltır. "
        "Yerel sunucu aynı anda tek istek kaldırıyorsa yavaşlatabilir."
    )))
    test_row.addStretch(1)
    test_box = QVBoxLayout()
    test_box.setSpacing(8)
    test_box.addLayout(test_row)
    test_box.addWidget(section.test_list)
    test_box.addWidget(section.test_result)
    retry_row = QHBoxLayout()
    retry_row.addWidget(section.retry_button)
    retry_row.addStretch(1)
    test_box.addLayout(retry_row)
    field(chat_layout, t("Test"), test_box, help=t(
        "Seçili modeli senaryolarla dener. Ücretli modelde önce tahmini tutarı sorar; test "
        "bütçesi bu tahminin iki katıyla sınırlanır; yeniden denemede yalnız kalanların payı "
        "sorulur. Yalnız yazı modelleri denenir."
    ))
    detail.addWidget(section.chat_box)
    section.kind_info = meta_label("")
    section.kind_info.setWordWrap(True)
    section.kind_info.setAccessibleName(t("Model bilgisi"))
    section.kind_info.setVisible(False)
    detail.addWidget(section.kind_info)
    detail.addLayout(button_row(section.remove_button))
    section.detail.setVisible(False)  # reload() model varsa gösterir
    section.model_list.currentItemChanged.connect(section._selection_changed)
    # Test edilmiş modellerden çıkan önerilen düzen (ana + zor işler) ve tek tık uygulama.
    section.layout_label = meta_label("")
    section.layout_label.setVisible(False)
    section.apply_layout_button = QPushButton(t("Bu düzeni uygula"))
    section.apply_layout_button.clicked.connect(section._apply_layout)
    section.apply_layout_button.setVisible(False)
    # Geniş alanda liste solda, ayrıntı sağda; dar alanda ayrıntı listenin altına iner.
    section.model_split = QBoxLayout(QBoxLayout.Direction.TopToBottom)
    section.model_split.setSpacing(16)
    left = QVBoxLayout()
    left.setSpacing(12)
    # "Sırala" liste sütununun başlığında, listenin sağ kenarıyla hizalı: eskiden bütün sayfa
    # genişliğine yaslanıp kaydırma çubuğuna biniyordu (UX-03).
    section.sort_bar = QWidget()
    section.sort_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    sort_row = QHBoxLayout(section.sort_bar)
    sort_row.setContentsMargins(0, 0, 0, 0)
    sort_row.setSpacing(8)
    sort_row.addStretch(1)
    sort_row.addWidget(section.filter_label, 0, Qt.AlignmentFlag.AlignVCenter)
    sort_row.addWidget(section.model_filter, 0, Qt.AlignmentFlag.AlignVCenter)
    sort_row.addWidget(section.sort_label, 0, Qt.AlignmentFlag.AlignVCenter)
    sort_row.addWidget(section.model_sort, 0, Qt.AlignmentFlag.AlignVCenter)
    left.addWidget(section.sort_bar)
    # Gizli başlar: reload() iki ve daha çok modelde açar; demo/boş listede sıralanacak şey yok.
    section.sort_bar.setVisible(False)
    section.model_filter.setVisible(False)
    section.filter_label.setVisible(False)
    section.model_sort.setVisible(False)
    section.sort_label.setVisible(False)
    left.addWidget(section.model_list)
    left.addWidget(section.model_empty)
    left.addWidget(section.layout_label)
    section.apply_layout_button.setMinimumWidth(88)
    left.addLayout(section._tip_after(section.apply_layout_button, t(
        "Test sonuçlarına göre önerilen Beyin, Zor işler ve bilgisayar kullanımı "
        "modellerini tek tıkla ayara yazar. Ayarlardan çıkınca geçerli olur."
    )))
    left.addStretch(1)
    section.model_split.addLayout(left, 1)
    section.model_split.addWidget(section.detail, 1, Qt.AlignmentFlag.AlignTop)
    models.addLayout(section.model_split)


def build_add_box(section: ProviderSection, layout: QVBoxLayout) -> None:
    add_box, add = group(t("Model ekle"))
    # Form tam genişliğe yayılmasın: okunur bir sütun genişliğinde, solda.
    add_box.setMaximumWidth(FORM_MAX_WIDTH)
    layout.addWidget(add_box)
    section.add_connection = QComboBox()
    section.add_connection.setAccessibleName(t("Modelin bağlantısı"))
    section.add_connection.currentIndexChanged.connect(section._connection_changed)
    section.model_name = QComboBox()
    section.model_name.setEditable(True)
    section.model_name.setAccessibleName(t("Model"))
    section.model_hint = section.model_name.lineEdit()
    section.model_name.editTextChanged.connect(section._model_text_changed)
    section.fetch_button = QPushButton(t("Listeyi getir"))
    section.fetch_button.clicked.connect(section._fetch_models)
    model_row = QHBoxLayout()
    model_row.setSpacing(8)
    model_row.addWidget(section.model_name, 1)
    model_row.addWidget(section.fetch_button)
    section.alias = QLineEdit()
    section.alias.setAccessibleName(t("Model takma adı"))
    section.paid = QCheckBox(t("Ücretli model"))
    section.input_price = QLineEdit("0")
    section.input_price.setAccessibleName(t("Girdi USD/milyon"))
    section.output_price = QLineEdit("0")
    section.output_price.setAccessibleName(t("Çıktı USD/milyon"))
    section.price_box = QWidget()
    section.price_box.setObjectName("cardRow")
    prices = QVBoxLayout(section.price_box)
    prices.setContentsMargins(0, 0, 0, 0)
    prices.setSpacing(12)
    field(prices, t("Girdi fiyatı (USD / milyon jeton)"), section.input_price)
    field(prices, t("Çıktı fiyatı (USD / milyon jeton)"), section.output_price)
    section.price_box.setVisible(False)
    section._listed = []
    section.kind = QComboBox()
    section.kind.setAccessibleName(t("Model türü"))
    section.kind.addItem(t("Sohbet"), "chat")
    section.kind.addItem(t("Resim"), "image")
    section.kind.addItem(t("Ses", context="provider"), "speech")
    set_i18n_context(section.kind, "provider")
    section.image_price = QLineEdit("0")
    section.image_price.setAccessibleName(t("Resim başına USD"))
    section.image_box = QWidget()
    section.image_box.setObjectName("cardRow")
    image_layout = QVBoxLayout(section.image_box)
    image_layout.setContentsMargins(0, 0, 0, 0)
    field(
        image_layout, t("Resim başına fiyat (USD)"), section.image_price,
        t("Her çağrıda bütçeden bu tutar ayrılır (rezervasyon)."),
    )
    section.image_box.setVisible(False)
    section.speech_protocol = QComboBox()
    section.speech_protocol.setAccessibleName(t("Ses protokolü"))
    section.speech_protocol.addItem(t("OpenAI uyumlu · OpenRouter vb."), "openai")
    section.speech_protocol.addItem("Gemini API", "gemini")
    section.speech_box = QWidget()
    section.speech_box.setObjectName("cardRow")
    speech_layout = QVBoxLayout(section.speech_box)
    speech_layout.setContentsMargins(0, 0, 0, 0)
    field(speech_layout, t("Protokol"), section.speech_protocol)
    section.speech_cost = meta_label("")
    section.speech_cost.setWordWrap(True)
    speech_layout.addWidget(section.speech_cost)
    section.speech_box.setVisible(False)
    section.make_primary = QCheckBox(t("Beyin modeli yap"))
    section.kind.currentIndexChanged.connect(section._sync_kind)
    section.paid.toggled.connect(section._sync_kind)
    section.input_price.textChanged.connect(section._sync_kind)
    section.output_price.textChanged.connect(section._sync_kind)
    field(add, t("Bağlantı"), section.add_connection)
    field(add, t("Tür"), section.kind)
    field(add, t("Model"), model_row)
    field(add, t("Takma ad"), section.alias)
    add.addLayout(with_help(section.paid, t(
        "Modelin kullanım başına ücret aldığını işaretler ve fiyat alanlarını açar. "
        "Ücretli model bütçe korumasına takılır; ücretli kullanım izni ayar dosyasından "
        "verilir."
    )))
    add.addWidget(section.price_box)
    add.addWidget(section.image_box)
    add.addWidget(section.speech_box)
    add.addWidget(section.make_primary)
    section.add_button = QPushButton(t("Ekle"))
    section.add_button.setObjectName("primary")
    section.add_button.clicked.connect(section._add_model)
    section.cli_test_button = QPushButton(t("Aboneliği test et"))
    section.cli_test_button.setToolTip(t("Küçük bir gerçek istek atar; kotadan az harcar."))
    section.cli_test_button.clicked.connect(section._test_cli)
    add.addLayout(button_row(section.cli_test_button, section.add_button))


def show_listed_models(section: ProviderSection, *, refill: bool = False) -> None:
    """Getirilen listeden yalnız seçili türü gösterir; elle yazılan ad tür değişince korunur."""
    combo, listed = section.model_name, section._listed
    kind = str(section.kind.currentData() or "chat")
    if not refill and (not listed or combo.property("shownKind") == kind):
        return
    combo.setProperty("shownKind", kind)
    typed = combo.currentText()
    models = [model for model in listed if model_kind(model) == kind]
    combo.clear()
    combo.addItems(models)
    if not refill and typed and typed not in listed:
        combo.setEditText(typed)
    if not listed:
        return
    found = {
        "chat": t("{count} sohbet modeli listelendi."),
        "image": t("{count} resim modeli listelendi."),
        "speech": t("{count} ses modeli listelendi."),
    }[kind]
    section.status.setText(
        found.format(count=len(models)) if models
        else t("Bu bağlantıda bu türde model bulunamadı; adını elle yazabilirsin.")
    )


def build_connections_box(section: ProviderSection, layout: QVBoxLayout) -> None:
    section.connection_toggle = QPushButton(t("Bağlantı ekle veya düzenle"))
    section.connection_toggle.setObjectName("ghost")
    section.connection_toggle.setCheckable(True)
    line = divider()
    line.setMaximumWidth(FORM_MAX_WIDTH)
    layout.addWidget(line)
    layout.addWidget(section.connection_toggle, 0, Qt.AlignmentFlag.AlignLeft)
    section.connection_box, conn = group(
        t("Bağlantılar"),
        t("Modellerin çalıştığı sunucular. Listeden seçip düzenle ya da yenisini yaz."),
        divided=False,
    )
    section.connection_box.setVisible(False)
    section.connection_box.setMaximumWidth(FORM_MAX_WIDTH)
    section.connection_toggle.toggled.connect(section.connection_box.setVisible)
    layout.addWidget(section.connection_box)
    section.endpoint_list = QListWidget()
    section.endpoint_list.setAccessibleName(t("Tanımlı bağlantılar"))
    section.endpoint_list.currentItemChanged.connect(section._select)
    conn.addWidget(section.endpoint_list)
    section.preset = QComboBox()
    section.preset.setAccessibleName(t("Bağlantı şablonu"))
    for index, (label, *_rest) in enumerate(PRESETS):
        section.preset.addItem(t(label), index)
    section.preset.activated.connect(section._apply_preset)
    section.endpoint_id = QLineEdit()
    section.endpoint_id.setAccessibleName(t("Bağlantı kimliği"))
    section.endpoint_id.setMaxLength(40)
    section.base_url = QLineEdit()
    section.base_url.setAccessibleName(t("Bağlantı adresi"))
    section.needs_key = QCheckBox(t("API anahtarı gerekli"))
    section.needs_key.setChecked(True)
    section.key = QLineEdit()
    section.key.setAccessibleName(t("API anahtarı"))
    section.key.setEchoMode(QLineEdit.EchoMode.Password)
    field(conn, t("Şablon", context="provider"), section.preset, label_context="provider")
    field(conn, t("Kimlik (kısa ad)"), section.endpoint_id)
    field(conn, t("Adres"), section.base_url)
    conn.addWidget(section.needs_key)
    field(conn, t("API anahtarı"), section.key, help=t(
        "Anahtar Windows kimlik kasasına yazılır, ayar dosyasına (YAML) asla girmez. "
        "Kaydedince alan temizlenir; boş bırakırsan kayıtlı anahtar korunur."
    ))
    section.test_button = QPushButton(t("Bağlantıyı test et"))
    section.test_button.clicked.connect(section._test_connection)
    section.save_button = QPushButton(t("Bağlantıyı kaydet"))
    section.save_button.setObjectName("primary")
    section.save_button.clicked.connect(section._save)
    section.delete_button = QPushButton(t("Bağlantıyı sil"))
    section.delete_button.setObjectName("danger")
    section.delete_button.clicked.connect(section._delete)
    conn.addLayout(button_row(
        section.delete_button, section.test_button, section.save_button,
    ))
