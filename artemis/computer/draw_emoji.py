"""Konu adı -> emoji -> kalem çizgisi (ADR 0102). Sözlük çevrimdışıdır; model ölçümünde fil,
zürafa, kardan adam ve kale yanlış seçilmişti (2026-12-24, 25/30). Çizgiler Windows'un kendi
Segoe UI Emoji yazı tipinin dış hatlarıdır, ek dosya taşınmaz."""

from __future__ import annotations

import os
import re
from functools import cache
from pathlib import Path

Stroke = list[tuple[float, float]]

# "ad,ad,... emoji"; adlar küçük harf, tek kod noktalı emoji.
_WORDS = """
kedi,cat 🐱|köpek,dog 🐶|fil,elephant 🐘|zürafa,giraffe 🦒|aslan,lion 🦁|kaplan,tiger 🐯
ayı,bear 🐻|panda 🐼|koala 🐨|maymun,monkey 🐵|tavşan,rabbit,bunny 🐰|tilki,fox 🦊|kurt,wolf 🐺
at,horse 🐴|tek boynuzlu at,unicorn 🦄|zebra 🦓|inek,cow 🐮|domuz,pig 🐷|koyun,sheep 🐑
keçi,goat 🐐|deve,camel 🐫|fare,mouse 🐭|sıçan,rat 🐀|hamster 🐹|sincap,squirrel 🐿
kirpi,hedgehog 🦔|yarasa,bat 🦇|geyik,deer 🦌|gergedan,rhino 🦏|su aygırı,hipopotam,hippo 🦛
kanguru,kangaroo 🦘|goril,gorilla 🦍|tavuk,chicken 🐔|horoz,rooster 🐓|civciv,chick 🐤|kuş,bird 🐦
penguen,penguin 🐧|kartal,eagle 🦅|ördek,duck 🦆|baykuş,owl 🦉|kuğu,swan 🦢|flamingo 🦩
tavus kuşu,peacock 🦚|papağan,parrot 🦜|kurbağa,frog 🐸|timsah,crocodile 🐊|kaplumbağa,turtle 🐢
kertenkele,lizard 🦎|yılan,snake 🐍|ejderha,ejder,dragon 🐉|dinozor,dinosaur 🦕|t-rex 🦖
balina,whale 🐳|yunus,dolphin 🐬|balık,fish 🐟|köpek balığı,köpekbalığı,shark 🦈
ahtapot,octopus 🐙|yengeç,crab 🦀|ıstakoz,lobster 🦞|karides,shrimp 🦐|kalamar,squid 🦑
salyangoz,snail 🐌|kelebek,butterfly 🦋|arı,bee 🐝|karınca,ant 🐜|uğur böceği,ladybug 🐞
böcek,tırtıl,caterpillar 🐛|örümcek,spider 🕷|örümcek ağı,spider web 🕸|akrep,scorpion 🦂
sivrisinek,mosquito 🦟|deniz kabuğu,shell 🐚|pati,paw 🐾|ağaç,tree 🌳|çam ağacı,çam,pine 🌲
yılbaşı ağacı,noel ağacı,christmas tree 🎄|palmiye,palm tree 🌴|kaktüs,cactus 🌵
çiçek,papatya,flower 🌼|gül,rose 🌹|lale,tulip 🌷|ayçiçeği,sunflower 🌻|yaprak,leaf 🍃
yonca,clover 🍀|mantar,mushroom 🍄|kalp,heart ♥|kırık kalp,broken heart 💔|yıldız,star ⭐
güneş,sun ☀|ay,moon 🌙|dünya,earth 🌍|satürn,gezegen,planet 🪐|bulut,cloud ☁|yağmur,rain 🌧
şimşek,yıldırım,lightning ⚡|gökkuşağı,rainbow 🌈|kar tanesi,snowflake ❄|kardan adam,snowman ⛄
ateş,alev,fire 🔥|su damlası,damla,drop 💧|dalga,wave 🌊|yanardağ,volkan,volcano 🌋|dağ,mountain ⛰
elma,apple 🍎|armut,pear 🍐|portakal,orange 🍊|limon,lemon 🍋|muz,banana 🍌|karpuz,watermelon 🍉
üzüm,grapes 🍇|çilek,strawberry 🍓|kiraz,cherry 🍒|şeftali,peach 🍑|ananas,pineapple 🍍
hindistan cevizi,coconut 🥥|kivi,kiwi 🥝|domates,tomato 🍅|patlıcan,eggplant 🍆|avokado,avocado 🥑
havuç,carrot 🥕|mısır,corn 🌽|biber,pepper 🌶|brokoli 🥦|ekmek,bread 🍞|kruvasan,croissant 🥐
peynir,cheese 🧀|yumurta,egg 🥚|hamburger,burger 🍔|patates kızartması,fries 🍟|pizza 🍕
sosisli,hot dog 🌭|sandviç,sandwich 🥪|taco 🌮|makarna,spagetti,spaghetti 🍝|suşi,sushi 🍣
dondurma,ice cream 🍦|donut 🍩|kurabiye,cookie 🍪|pasta,cake 🎂|kek,cupcake 🧁
çikolata,chocolate 🍫|şeker,candy 🍬|lolipop,lollipop 🍭|bal,honey 🍯
kahve,kahve fincanı,fincan,coffee,cup ☕|çay,tea 🍵|çaydanlık,teapot 🫖|kaşık,spoon 🥄
bıçak,knife 🔪|ev,house 🏠|bina,apartman,building 🏢|okul,school 🏫|hastane,hospital 🏥
fabrika,factory 🏭|kale,şato,castle 🏰|cami,mosque 🕌|kilise,church ⛪
eyfel kulesi,eiffel tower 🗼|özgürlük heykeli,statue of liberty 🗽|çadır,tent ⛺
dönme dolap,ferris wheel 🎡|köprü,bridge 🌉|ada,island 🏝|araba,otomobil,car 🚗
yarış arabası,race car 🏎|taksi,taxi 🚕|otobüs,bus 🚌|polis arabası,police car 🚓
ambulans,ambulance 🚑|itfaiye,fire truck 🚒|kamyon,truck 🚚|traktör,tractor 🚜
motosiklet,motor,motorcycle 🏍|bisiklet,bicycle,bike 🚲|tren,train 🚂|metro 🚇
uçak,airplane,plane ✈|helikopter,helicopter 🚁|roket,rocket 🚀|ufo,uçan daire 🛸|gemi,ship 🚢
yelkenli,sailboat ⛵|tekne,kayık,boat 🛶|çapa,anchor ⚓|trafik lambası,traffic light 🚦
futbol topu,top,soccer ball,ball ⚽|basketbol topu,basketball 🏀|tenis topu,tennis ball 🎾
voleybol topu,volleyball 🏐|boks eldiveni,boxing glove 🥊|kupa,trophy 🏆|madalya,medal 🏅
gitar,guitar 🎸|keman,violin 🎻|piyano,piano 🎹|davul,drum 🥁|trompet,trumpet 🎺
saksafon,saxophone 🎷|mikrofon,microphone 🎤|kulaklık,headphones 🎧
nota,müzik notası,music note 🎵|palet,palette 🎨|oyun kolu,gamepad 🎮|zar,dice 🎲|yapboz,puzzle 🧩
oyuncak ayı,teddy bear 🧸|balon,balloon 🎈|hediye,hediye kutusu,gift 🎁
bilgisayar,computer,laptop 💻|telefon,phone 📱|televizyon,tv 📺|kamera,fotoğraf makinesi,camera 📷
radyo,radio 📻|saat,kol saati,watch ⌚|çalar saat,alarm clock ⏰|ampul,lamba,light bulb 💡
fener,flashlight 🔦|mum,candle 🕯|pil,battery 🔋|kitap,book 📖|kalem,pencil ✏|makas,scissors ✂
cetvel,ruler 📏|ataş,paperclip 📎|zarf,mektup,envelope ✉|klasör,folder 📁|anahtar,key 🔑
kilit,lock 🔒|çekiç,hammer 🔨|testere,saw 🪚|tornavida,screwdriver 🪛|balta,axe 🪓|kılıç,sword 🗡
kalkan,shield 🛡|bomba,bomb 💣|mıknatıs,magnet 🧲|dişli,çark,gear ⚙|merdiven,ladder 🪜
kova,bucket 🪣|sandalye,chair 🪑|yatak,bed 🛏|koltuk,couch 🛋|kapı,door 🚪|ayna,mirror 🪞
tuvalet,toilet 🚽|küvet,bathtub 🛁|süpürge,broom 🧹|sepet,basket 🧺|şemsiye,umbrella ☂
gözlük,glasses 👓|güneş gözlüğü,sunglasses 🕶|şapka,hat 🎩|kep,cap 🧢|taç,crown 👑|yüzük,ring 💍
elmas,diamond 💎|tişört,gömlek,shirt 👕|pantolon,pants 👖|elbise,dress 👗|ayakkabı,shoe 👟
çizme,boot 👢|çorap,socks 🧦|eldiven,gloves 🧤|atkı,scarf 🧣|çanta,bag 👜|sırt çantası,backpack 🎒
gülen yüz,mutlu yüz,yüz,smiley,smiley face 🙂|üzgün yüz,sad face 🙁|kızgın yüz,angry face 😠
göz,eye 👁|kulak,ear 👂|burun,nose 👃|ağız,mouth 👄|diş,tooth 🦷|el,hand ✋|ayak,foot 🦶
kemik,bone 🦴|beyin,brain 🧠|kurukafa,kafatası,skull 💀|ayak izi,footprints 👣
insan,adam,person,man 🧍|çocuk,erkek çocuk,boy 👦|kız,kız çocuğu,girl 👧|bebek,baby 👶
kadın,woman 👩|dede 👴|nine 👵|polis,police officer 👮|prenses,princess 👸
prens,prince,kral,king 🤴|ninja 🥷|robot 🤖|uzaylı,alien 👽|hayalet,ghost 👻|canavar,monster 👾
büyücü,wizard 🧙|vampir,vampire 🧛|peri,fairy 🧚|deniz kızı,mermaid 🧜|noel baba,santa 🎅
melek,angel 👼|balkabağı,pumpkin 🎃|piyon,pawn ♟|mikroskop,microscope 🔬|teleskop,telescope 🔭
iğne,syringe 💉|ilaç,hap,pill 💊|çöp kutusu,trash can 🗑|bayrak,flag 🚩|pusula,compass 🧭
harita,map 🗺|kum saati,hourglass ⏳|zil,çan,bell 🔔|megafon,megaphone 📣
"""
_CASE = re.compile(r"(?<=[^aeıioöuü])[ıiuü]$|(?<=[aeıioöuü])[ys][ıiuü]$")
_HARD = str.maketrans("bcdğ", "pçtk")


@cache
def _table() -> dict[str, str]:
    names: dict[str, str] = {}
    for entry in _WORDS.strip().replace("\n", "|").split("|"):
        words, char = entry.rsplit(" ", 1)
        names.update(dict.fromkeys(words.split(","), char))
    return names


def emoji_for(subject: str) -> str | None:
    """Sözlükteki emoji. Türkçede asıl ad sondadır: "gülen sarı kedi" kedidir; "kediyi" de."""
    name = emoji_name(subject)
    return _table()[name] if name is not None else None


def emoji_name(subject: str) -> str | None:
    """Konuya en yakın sözlük adı. "Kedi ve köpek" tek emojiyle çizilemez."""
    names, words = _table(), subject.split()
    if {"ve", "ile", "and", "with"} & set(words):
        return None
    for start in range(len(words)):
        tail = " ".join(words[start:])
        stem = _CASE.sub("", tail)
        # "ağacı" -> ağaç, "köpeği" -> köpek: ek gelince yumuşayan son ses.
        for form in (tail, stem, stem[:-1] + stem[-1:].translate(_HARD)):
            if form in names:
                return form
    return None


def picked_emoji(reply: str) -> str | None:
    """Model yanıtındaki ilk çizilebilir emoji."""
    return next((c for c in reply if ord(c) > 0x2190 and glyph_strokes(c)), None)


def glyph_strokes(char: str) -> list[Stroke]:
    """Yazı tipindeki dış hatlar; yazı tipi ya da karakter yoksa boş."""
    from PySide6.QtGui import QPolygonF, QRawFont, QTransform

    font = QRawFont(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/seguiemj.ttf"), 1000)
    indexes = font.glyphIndexesForString(char) if font.isValid() else []
    if not indexes or not indexes[0]:
        return []
    path = font.pathForGlyph(indexes[0])
    return [
        [(point.x(), point.y()) for point in polygon]
        for polygon in map(QPolygonF.toList, path.toSubpathPolygons(QTransform()))
        if len(polygon) > 1
    ]
