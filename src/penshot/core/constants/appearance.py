"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: appearance.py
@Description: 角色外观词表：按语言分组，供 appearance_anchors 归类与排除
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/10
"""

# 词表按语言分组维护：新增语言时只追加对应集合，提取规则无需改动。
# 中文按子串匹配；英文按单词边界匹配并容忍常见屈折后缀（见 contains_keyword）。

# 情绪 / 表情 / 表演 / 动作 / 道具词汇：命中即整句排除
EXCLUDE_KEYWORDS_ZH = frozenset(
    {
        "神情",
        "表情",
        "眼神",
        "焦急",
        "惊喜",
        "紧张",
        "微笑",
        "哭",
        "笑",
        "喊",
        "说",
        "道",
        "动作",
        "骑",
        "掏出",
        "拿出",
        "手持",
        "手拿",
        "拿着",
        "握",
        "抱",
        "推",
        "拉",
        "抓",
        "跑",
        "走",
        "蹲",
        "站",
        "坐",
        "擦",
        "低头",
        "抬头",
        "转身",
        "湿漉",
        # 瞬时表情/泪光不是身份特征，不能进入三视图参考
        "泛红",
        "含泪",
        "泪光",
        "泪痕",
        "红肿",
    }
)

EXCLUDE_KEYWORDS_EN = frozenset(
    {
        "smile",
        "grin",
        "laugh",
        "cry",
        "tears",
        "tearful",
        "frown",
        "scowl",
        "expression",
        "emotion",
        "emotional",
        "angry",
        "sad",
        "happy",
        "nervous",
        "anxious",
        "calm",
        "surprised",
        "shocked",
        "scared",
        "frightened",
        "excited",
        "confused",
        "determined",
        "hopeful",
        "gentle",
        "kind",
        "gaze",
        "stare",
        "look",
        "glance",
        "walk",
        "run",
        "ride",
        "hold",
        "carry",
        "grab",
        "wipe",
        "sitting",
        "standing",
        "kneeling",
        "crouching",
        "squatting",
        "leaning",
        "reach",
        "push",
        "pull",
        "entering",
        "leaving",
        "approach",
        "waving",
        "book",
        "notebook",
        "basketball",
        "ball",
        "phone",
        "pen",
        "umbrella",
        "letter",
        "cup",
        "bottle",
        "flower",
    }
)

EXCLUDE_KEYWORDS = EXCLUDE_KEYWORDS_ZH | EXCLUDE_KEYWORDS_EN

# 具体服装名词：用于识别“服装子句”，模糊的“装扮/outfit”不算
GARMENT_NOUNS_ZH = frozenset(
    {
        "外套",
        "大衣",
        "雨衣",
        "夹克",
        "风衣",
        "衬衫",
        "T恤",
        "卫衣",
        "毛衣",
        "背心",
        "西装",
        "套装",
        "校服",
        "连衣裙",
        "制服",
        "长裤",
        "短裤",
        "裤",
        "裙",
        "鞋",
        "靴",
        "袜",
        "帽",
        "围巾",
        "手套",
    }
)

GARMENT_NOUNS_EN = frozenset(
    {
        "coat",
        "overcoat",
        "trench coat",
        "raincoat",
        "jacket",
        "blazer",
        "suit",
        "uniform",
        "shirt",
        "t-shirt",
        "tshirt",
        "blouse",
        "sweater",
        "jumper",
        "hoodie",
        "sweatshirt",
        "cardigan",
        "vest",
        "waistcoat",
        "dress",
        "gown",
        "skirt",
        "pants",
        "trousers",
        "jeans",
        "shorts",
        "leggings",
        "overalls",
        "robe",
        "apron",
        "scarf",
        "glove",
        "mitten",
        "shoe",
        "sneaker",
        "boot",
        "sandal",
        "sock",
        "hat",
        "cap",
        "beanie",
        "helmet",
        "belt",
        "tie",
        "swimsuit",
        "pajamas",
        "pyjamas",
    }
)

GARMENT_NOUNS = GARMENT_NOUNS_ZH | GARMENT_NOUNS_EN

# 泛化服装描述：不是具体款式，但能证明“这确实在描述人物穿着”，
# 用于回填时排除“羊毛”这类只有材质的碎片，避免拼成无服装类型的伪描述。
GENERIC_OUTFIT_KEYWORDS_ZH = frozenset(
    {"衣物", "衣服", "着装", "装束", "服装", "穿着", "穿搭", "行头"}
)

GENERIC_OUTFIT_KEYWORDS_EN = frozenset(
    {"clothing", "clothes", "outfit", "attire", "garment", "wear"}
)

GENERIC_OUTFIT_KEYWORDS = GENERIC_OUTFIT_KEYWORDS_ZH | GENERIC_OUTFIT_KEYWORDS_EN

# 临时穿戴物：可披、裹、搭在人物身上的覆盖物，不属于人物固有服装。
# 它们可能出现在 character_outfits 里（如“裹着旧羊毛毯”），但只能作为场景/道具
# 表现，不得写入人物服装锚点，也不参与服装完整性判定。
TEMPORARY_WEAR_KEYWORDS_ZH = frozenset(
    {
        "毛毯",
        "毯子",
        "披肩",
        "披巾",
        "浴巾",
        "毛巾",
        "被子",
        "斗篷",
        "外套披搭",
    }
)

TEMPORARY_WEAR_KEYWORDS_EN = frozenset(
    {
        "blanket",
        "throw blanket",
        "throw",
        "shawl",
        "wrap",
        "towel",
        "cape",
        "cloak",
        "duvet",
    }
)

TEMPORARY_WEAR_KEYWORDS = TEMPORARY_WEAR_KEYWORDS_ZH | TEMPORARY_WEAR_KEYWORDS_EN

# 人物携带物：被拿、握、携带的物件，既不是服装也不是配饰锚点
CARRIED_ITEM_KEYWORDS_ZH = frozenset(
    {
        "手机",
        "电话",
        "听筒",
        "话筒",
        "钥匙",
        "钱包",
        "手提包",
        "背包",
        "挎包",
        "雨伞",
        "相册",
        "茶杯",
        "杯子",
        "信件",
        "纸条",
    }
)

CARRIED_ITEM_KEYWORDS_EN = frozenset(
    {
        "smartphone",
        "phone",
        "cellphone",
        "keys",
        "wallet",
        "handbag",
        "backpack",
        "umbrella",
        "photo album",
        "cup",
        "letter",
        "note",
    }
)

CARRIED_ITEM_KEYWORDS = CARRIED_ITEM_KEYWORDS_ZH | CARRIED_ITEM_KEYWORDS_EN

# 颜色词：用于判断服装描述是否包含颜色要素（0.4.5 服装完整性）
# 中文按子串匹配，因此只用“蓝/白/米色”等不会与他词混淆的最小词；英文按单词边界。
COLOR_KEYWORDS_ZH = frozenset(
    {
        "红",
        "橙",
        "黄",
        "绿",
        "青",
        "蓝",
        "紫",
        "黑",
        "白",
        "灰",
        "棕",
        "褐",
        "粉",
        "米色",
        "米白",
        "藏青",
        "卡其",
        "银色",
        "金色",
        "彩色",
        "素色",
        "深色",
        "浅色",
        "暗色",
        "亮色",
    }
)

COLOR_KEYWORDS_EN = frozenset(
    {
        "red",
        "orange",
        "yellow",
        "green",
        "cyan",
        "blue",
        "purple",
        "violet",
        "black",
        "white",
        "gray",
        "grey",
        "brown",
        "beige",
        "pink",
        "navy",
        "khaki",
        "gold",
        "golden",
        "silver",
        "crimson",
        "scarlet",
        "teal",
        "maroon",
        "ivory",
        "cream",
        "tan",
        "indigo",
        "turquoise",
        "lavender",
        "magenta",
        "burgundy",
    }
)

COLOR_KEYWORDS = COLOR_KEYWORDS_ZH | COLOR_KEYWORDS_EN

# 颜色族：把中英文同义/近义颜色归一，避免「蓝 -> blue」这类同色改写被当成配色漂移。
# 未列出的颜色词以自身作为族名；泛指色（深色/浅色/彩色等）视为通配，不构成冲突。
COLOR_FAMILIES: dict[str, str] = {
    "红": "red",
    "crimson": "red",
    "scarlet": "red",
    "橙": "orange",
    "orange": "orange",
    "黄": "yellow",
    "yellow": "yellow",
    "绿": "green",
    "green": "green",
    "青": "cyan",
    "cyan": "cyan",
    "teal": "cyan",
    "turquoise": "cyan",
    "蓝": "blue",
    "藏青": "blue",
    "blue": "blue",
    "navy": "blue",
    "indigo": "blue",
    "紫": "purple",
    "purple": "purple",
    "violet": "purple",
    "lavender": "purple",
    "magenta": "purple",
    "黑": "black",
    "black": "black",
    "白": "white",
    "米白": "white",
    "white": "white",
    "ivory": "white",
    "cream": "white",
    "灰": "gray",
    "gray": "gray",
    "grey": "gray",
    "棕": "brown",
    "褐": "brown",
    "brown": "brown",
    "tan": "brown",
    "maroon": "brown",
    "burgundy": "brown",
    "粉": "pink",
    "pink": "pink",
    "米色": "beige",
    "卡其": "beige",
    "beige": "beige",
    "khaki": "beige",
    "银色": "silver",
    "silver": "silver",
    "金色": "gold",
    "gold": "gold",
    "golden": "gold",
    "彩色": "colorful",
}

# 泛指色：描述“深浅/色调”而非具体颜色，与任何颜色都不构成漂移
COLOR_GENERIC_KEYWORDS = frozenset(
    {"深色", "浅色", "暗色", "亮色", "素色", "彩色", "colorful"}
)

# 材质词：用于判断服装描述是否包含材质要素（0.4.5 服装完整性）
MATERIAL_KEYWORDS_ZH = frozenset(
    {
        "棉",
        "棉质",
        "棉布",
        "麻",
        "亚麻",
        "真丝",
        "丝绸",
        "丝质",
        "缎面",
        "羊毛",
        "羊绒",
        "毛呢",
        "毛料",
        "皮革",
        "真皮",
        "帆布",
        "针织",
        "涤纶",
        "聚酯",
        "尼龙",
        "氨纶",
        "雪纺",
        "薄纱",
        "纱质",
        "混纺",
        "布料",
        "面料",
        "织物",
        "化纤",
        "制服布料",
        "灯芯绒",
        "腈纶",
        "莫代尔",
        "摇粒绒",
    }
)

MATERIAL_KEYWORDS_EN = frozenset(
    {
        "cotton",
        "linen",
        "silk",
        "satin",
        "wool",
        "cashmere",
        "polyester",
        "nylon",
        "denim",
        "leather",
        "canvas",
        "knit",
        "knitted",
        "velvet",
        "chiffon",
        "fleece",
        "tweed",
        "corduroy",
        "spandex",
        "rayon",
        "mesh",
        "lace",
        "suede",
        "flannel",
        "mohair",
        "acrylic",
        "modal",
    }
)

MATERIAL_KEYWORDS = MATERIAL_KEYWORDS_ZH | MATERIAL_KEYWORDS_EN

# 外观状态词：湿/干/破损/褪色等，用于保留“肩头微湿”这类状态子句。
# 注意只用不会误命中普通词的最小词形：单字“色”会命中“角色/特色”，
# 把“男性声音角色”误判成服装状态，因此保留“颜色/褪色”完整词。
STATE_KEYWORDS_ZH = frozenset({"湿", "干", "破", "脏", "褶皱", "褪色", "颜色"})

STATE_KEYWORDS_EN = frozenset(
    {
        "wet",
        "damp",
        "soaked",
        "drenched",
        "dry",
        "torn",
        "ripped",
        "dirty",
        "stained",
        "wrinkled",
        "creased",
        "faded",
        "frayed",
        "patched",
        "color",
        "colored",
        "coloured",
    }
)

STATE_KEYWORDS = STATE_KEYWORDS_ZH | STATE_KEYWORDS_EN

HAIR_KEYWORDS_ZH = frozenset({"头发", "发型", "短发", "长发", "马尾", "辫", "刘海"})

HAIR_KEYWORDS_EN = frozenset(
    {
        "hair",
        "hairstyle",
        "ponytail",
        "braid",
        "pigtail",
        "bangs",
        "fringe",
        "bun",
        "curls",
        "curly",
        "bald",
        "dreadlocks",
    }
)

HAIR_KEYWORDS = HAIR_KEYWORDS_ZH | HAIR_KEYWORDS_EN

FACE_KEYWORDS_ZH = frozenset(
    {"脸", "面容", "面庞", "五官", "肤色", "皮肤", "眼", "眉", "唇"}
)

FACE_KEYWORDS_EN = frozenset(
    {
        "face",
        "facial",
        "complexion",
        "skin",
        "eyebrow",
        "eyelash",
        "lips",
        "nose",
        "cheekbone",
        "jawline",
        "freckles",
        "beard",
        "mustache",
        "moustache",
        "stubble",
        "mole",
        "scar",
    }
)

FACE_KEYWORDS = FACE_KEYWORDS_ZH | FACE_KEYWORDS_EN

BODY_KEYWORDS_ZH = frozenset({"身材", "体型", "高挑", "魁梧", "瘦", "胖", "匀称"})

BODY_KEYWORDS_EN = frozenset(
    {
        "build",
        "physique",
        "figure",
        "height",
        "slim",
        "slender",
        "thin",
        "muscular",
        "stocky",
        "plump",
        "petite",
        "athletic",
        "chubby",
        "lanky",
        "curvy",
        "broad-shouldered",
        "well-built",
    }
)

BODY_KEYWORDS = BODY_KEYWORDS_ZH | BODY_KEYWORDS_EN

ACCESSORY_KEYWORDS_ZH = frozenset(
    {
        "眼镜",
        "耳环",
        "项链",
        "手链",
        "戒指",
        "围巾",
        "手套",
        "帽子",
        "背包",
        "挎包",
        "发带",
    }
)

ACCESSORY_KEYWORDS_EN = frozenset(
    {
        "glasses",
        "sunglasses",
        "spectacles",
        "earring",
        "necklace",
        "bracelet",
        "ring",
        "backpack",
        "handbag",
        "purse",
        "hairband",
        "headband",
        "hair clip",
        "brooch",
        "watch",
        "wristwatch",
    }
)

ACCESSORY_KEYWORDS = ACCESSORY_KEYWORDS_ZH | ACCESSORY_KEYWORDS_EN

# 服装域与配饰域重叠的“围巾/手套/帽子/scarf/glove/hat”统一归服装，
# 避免同一服饰被判成两个语义域
ACCESSORY_ONLY_KEYWORDS = ACCESSORY_KEYWORDS - GARMENT_NOUNS

# 鞋袜类常被单独提及（如“湿漉的鞋”），不参与“整体服装是否更换”的判定
FOOTWEAR_KEYWORDS_ZH = frozenset({"鞋", "靴", "袜"})

FOOTWEAR_KEYWORDS_EN = frozenset({"shoe", "sneaker", "boot", "sandal", "sock"})

FOOTWEAR_KEYWORDS = FOOTWEAR_KEYWORDS_ZH | FOOTWEAR_KEYWORDS_EN

# 跨片段比较着装用的“主体服装”词：上装/下装/连衣裙等，
# 已排除鞋袜与同时属于配饰的围巾/手套/帽子
MAIN_GARMENT_KEYWORDS = GARMENT_NOUNS - ACCESSORY_KEYWORDS - FOOTWEAR_KEYWORDS
