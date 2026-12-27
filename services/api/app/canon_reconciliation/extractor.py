from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Literal

CanonKindValue = Literal[
    "character_state",
    "relationship",
    "resource_state",
    "location_state",
    "character_knowledge",
    "future_knowledge",
    "story_thread",
    "progression",
    "timeline_event",
]


@dataclass(frozen=True)
class TextSpan:
    start_char: int
    end_char: int
    excerpt: str


@dataclass(frozen=True)
class ExtractedCanonCandidate:
    kind: CanonKindValue
    subject_key: str
    summary: str
    payload: dict[str, object]
    evidence: TextSpan
    uncertain: bool = False


@dataclass(frozen=True)
class ExtractedPreferenceCandidate:
    dimension: Literal[
        "pacing",
        "paragraphing",
        "dialogue_density",
        "narrative_distance",
        "tension",
        "sentence_style",
    ]
    compact_rule: str
    confidence: float
    comparison_metrics: dict[str, float | int]


_QUOTES = {"“": "”", "「": "」", "『": "』", '"': '"'}
_SENTENCE_ENDS = "。！？!?；;"
_NUMBER = r"[零〇一二三四五六七八九十百千万亿两\d]+"
_TIME = re.compile(
    rf"{_NUMBER}(?:(?:年|月|日|天|周|时辰)[前后]|年|月|日|号|点)|第{_NUMBER}[天日]|初{_NUMBER}"
    r"|次日|翌日|次年|当天|当晚|当夜|次月|同年|昨日|今天|昨天|清晨|傍晚|深夜|黎明"
)
_AMOUNT = re.compile(
    rf"(?:共计?|整整|足足|合计|总计|价值|多达)?{_NUMBER}(?:[.点]{_NUMBER})?"
    r"(?:元|块|万|两|枚|贯|文|金币|银币|灵石|石|匹|成|份|股|美元|银子|铜钱)"
)
_INJURY_VERB = r"[绞割砸压烫打砍摔扭划咬抓擦撞夹]伤"
_INJURY = (
    rf"(?:被[^被]{{0,16}}?|(?:把|将(?!被|会|要))[^被]{{1,16}}?){_INJURY_VERB}|"
    rf"{_INJURY_VERB}(?=了?(?:左|右)?(?:手|脚|腿|臂|指|肩|膝|腰|头|脸|胳膊))|"
    r"[摔扭]伤(?=了?$)|"
    r"(?P<bleeding>鲜?血顺着.{1,20}?(?:往下[滴流]|[滴流]了?下来))"
)
_INJURY_DOUBT = re.compile(
    r"假设|假想|倘使|假使|要不然|若非|要是|一旦|若是|如同|犹如|好比|[像如似]$|"
    r"想(?:着|道)?$|想象|害怕|仿佛|似乎|梦见|也许|当心|小心|提醒|警告"
)
_INJURY_SCENERY = re.compile(r"(?:树林|树木|树干|树枝|树皮|棵.{0,4}树|花草|草木)$")

# Match the consequence anywhere in the clause. The leftmost match wins so that
# an observation or a promise governs its complement ("发现林雪受伤", "答应离开").
_CHANGES = {
    "knowledge": r"得知|发现|知晓|明白(?!白)|意识到|查明|查出|弄清|查清|确认了|认出|获悉|揭开",
    "memory": r"记得|重生|重活一世|回到前世|穿越到",
    "promise": r"答应|承诺|许诺|发誓|起誓|立下.{0,5}(?:誓|军令状)|保证要|应下|约定|立誓",
    "decision": r"决定|决意|下定决心|同意了?",
    "relation": (
        r"结盟|结为|歃血为盟|结成同盟|缔结盟约|联手|结拜|订婚|定亲|成婚|成亲|结婚|离婚|"
        r"撕毁.{0,4}(?:盟约|婚约|契约)|退婚|解除婚约|决裂|背叛|敌对|反目|断绝关系|断交|恩断义绝|分道扬镳|和解|拜师"
    ),
    "health": (
        r"死亡|身亡|阵亡|去世|病逝|遇害|战死|身死|丧命|毙命|陨落|驾崩|牺牲了|"
        r"死讯|自尽|自刎|自缢|身故|殒命|死[在于了]|咽下了?最后一口气|断了气|停止了?呼吸|没了呼吸|失踪|失联|下落不明|"
        r"受伤|负伤|重伤|受了.{0,3}伤|中(?:箭|枪|弹|毒|了.{0,3}[箭枪毒刀])|"
        rf"(?P<injury>{_INJURY})|"
        r"(?:吐|咳|喷)出?.{0,4}血|倒在.{0,3}血泊|昏迷|昏倒|不省人事|苏醒|痊愈|康复|伤愈|复明|失血过多|"
        r"断了.{0,4}(?:腿|手|骨|臂|筋|指)|(?:腿|手|骨|臂|筋|指)(?:被.{0,4})?(?:断了|断裂|骨折)|"
        r"伤重|中了.{0,3}(?:毒|诅咒)|(?:聋|瞎)了|流产|染上|命悬一线|"
        r"确诊|病倒|失明|失聪|失忆|瘫痪|残废|失去.{0,4}(?:眼|手|臂|腿|记忆|意识|视力)|"
        r"(?:再也|从此|彻底|完全)(?:看不见|听不见|站不起来|握不住|无法行走|无法开口|无法修炼|不能动弹)|"
        r"(?:送|抬|推进).{0,6}(?:医院|医馆|救护车|急诊|手术室)|住院|出院|入院|送医|入殓|下葬"
    ),
    "rank": (
        r"冲破.{0,4}(?:瓶颈|桎梏|壁障)|突破|晋升|晋级|进阶|晋阶|踏入.{0,6}(?:境|期|阶)|迈入.{0,6}(?:境|期|阶)|"
        r"觉醒|渡劫成功|飞升|凝结.{0,3}(?:丹|婴)|凝成|练成|修成|炼成|习得|领悟了?|掌握了?(?=.{0,6}(?:术|法|咒|技|剑意))|"
        r"(?:筑基|金丹|元婴|结丹|化神|渡劫)(?:已成|初成|大成|成功|圆满)|"
        r"(?:修至|升到|踏进|跨入|跻身|凝出|结成|进入).{0,4}(?:境界|(?<![边秘困意逆幻梦绝])境|金丹|筑基|元婴|阶)|"
        r"(?:修为|境界|等级|魔力)(?:已[经]?|又|一举)?(?:提升|升至|跌至|跌落|尽失|全失|恢复)|"
        r"(?:修为|境界|等级|魔力).{1,12}(?:提到|提升到|跌到|升到|重归|降到)"
    ),
    "role": (
        r"成为|(?<![完变做达形合组造])成了|升任|出任|接任|接替|就任|继任|受封|获封|被封为|任命为|被任命|"
        r"入职|辞职|辞去|免职|革职|罢官|被开除|被辞退|卸任|拜入|加入|投奔|投靠|归顺|投效|改投|脱离|"
        r"叛出|被逐出|被赶出|入赘|被捕|获释|入狱|被关进|被囚禁|被流放|被放逐|"
        r"被押[入进往]|打入[天地]牢|被俘|被拘留|被判|被贬|贬为|停职|复职|升为|升官|被选为|当上|担任|接掌|改名为|改姓"
    ),
    "resource": (
        r"获得|得到|失去|耗尽|花费|用光|用尽|中得|分到|领到|得赐|获赐|获赠|拿到|取回|收回|寻回|"
        r"夺回|找回|买下|购入|买了|盘下|租下|抵押|典当|当掉|卖掉|卖出|卖了|卖给|变卖|赎回|收购|换来|换得|换取|"
        r"赚了|赚到|亏了|亏损|赔了|赔付|损失|欠下|借到|借来|借出|还清|还了|偿清|偿还|付清|凑齐|花光|赔光|亏空了|缴获|搜出|查获|抄出|"
        r"没收|丢失|遗失|抢走|夺走|骗走|被盗|被抢|被劫|被夺|被截|被烧毁|烧毁|毁掉|偷走|夺得|赢得|"
        r"收到|收下|分给|赐给|赏给|交出|交给|移交|划给|卖光|交还|转让(?!(?:书|合同|协议))|转给|递给|接过|转交|赠给|送给|归还|带走|"
        r"到账|到帐|入账|汇来|打入.{0,6}(?:卡|账户)|打款|汇入|转入|转账|支付|付了|存入|取出.{0,6}(?:元|万|两银)|"
        rf"(?:只剩下?|还剩|剩下|多了|少了)(?={_NUMBER}(?:元|万|块|两|枚|贯|文|成|股|金币|灵石|石|斤|袋|箱|兵|匹))"
    ),
    "custody": r"收入|收进|放入|放进|塞进|藏进|藏在|藏入|缝进|缝在|装进|揣进|锁进|纳入",
    "control": (
        r"冻结|查封|封存|没收|解冻|解封|封锁|接管|接手|掌管|执掌|掌握|掌控|控制了|调遣|听命于|调走|"
        r"解除了?职务|断供|查抄|抄家|扣押|扣下|吊销|撤销|"
        r"继承|授权|获准|允许|有权|无权|(?:可以|得以|获准|能够|可自由)(?:调动|调用|支配|动用|出入|使用)|"
        r"归.{1,8}(?:所有|掌管|保管|管理|支配)|(?:夺回|收回|交出|剥夺|丧失).{0,8}权"
    ),
    "move": (
        r"来到|抵达|到达|赶到|赶赴|进入|离开|离京|离城|迁至|搬到|迁往|搬进|住进|搬离|"
        r"逃出|逃离|逃到|逃往|逃回|返回|回到|赶回|撤离|撤到|撤回|奔赴|逃亡|出逃|流亡|动身前往|进驻|驻扎|进了|"
        r"走进|踏进|踏入|闯入|潜入|攻入|占领|出城|入城|进城|入京|进京|出海|登上"
    ),
    "truth": (
        r"证实|查实|实为|竟是|原来是|原来竟|正是(?=.{1,10}(?:凶手|幕后|内鬼|叛徒|真凶))|其实是|才是|竟然是|真凶是|揭穿|暴露了?身份|身份暴露|"
        r"是(?:假|伪造|冒充|仿制|赝品)|系伪造|被掉包|被调包|被篡改|被下毒|"
        r"亲生(?:父亲|母亲|儿子|女儿)|另有其人"
    ),
    "outcome": (
        r"获胜|取胜|落败|败北|战败|惨败|大败|大捷|败给|打败|赢了|输给|输了|战胜|击败|击退|击溃|"
        r"击杀|斩杀|重创|杀死|斩断.{0,10}(?:臂|手|腿|经脉|筋|飞剑)|"
        r"(?:刺穿|穿透).{0,6}(?:胸|心|腹|喉)|刺杀了|毒死|处死|斩首|俘虏了|生擒|擒获|攻破|攻克|攻占|攻陷|"
        r"攻下|夺取|收复|拿下|夺冠|夺魁|胜出|赢下|入选|中标|落榜|高中状元|"
        r"(?:夺|摘|位|名|拔)得?.{0,5}(?:第一|榜首|头筹|魁首)|"
        r"入援|驰援|增援|失守|沦陷|陷落|全军覆没|投降|归降|败退|破城|破.{1,8}[关城口寨营]$"
    ),
    "event": (
        r"签约|签订|签署|签下|签了|签字|签好|按下.{0,4}手印|盖上.{0,4}章|"
        r"成交|中止合作|解约|毁约|成立|破产|上市|倒闭|停业|停产|复工|开业|开张|"
        r"宣战|开战|停战|起兵|造反|谋反|叛乱|政变|登基|退位|即位|继位|加冕|"
        r"戴上了?.{0,6}(?:王冠|皇冠|冠冕)|册封|任命|罢免|封为|封了.{0,5}(?:王|官|侯|将军)|收为|逐出|赶出|废去|废掉|"
        r"被废|封印了|解除封印|处决|逮捕|关押|判处|判了|释放|救出|救下|被救|"
        r"成亲|怀孕|出生|诞生|生下|产下|毕业|被录取|失火|爆炸|坍塌|决堤|"
        r"翻了.{0,3}倍|暴涨|暴跌|跌至|涨到|跌到|毁于|付之一炬|变成废墟"
    ),
    "thread": r"秘密|谜团|追查|伏笔|真相|线索|身世",
    "timed": (
        r"出发|启程|启航|动身|出征|起航|开工|开学|开庭|开市|开幕|发兵|撤军|出兵|交付|发布"
    ),
}
_CHANGE = re.compile("|".join(f"(?P<{key}>{value})" for key, value in _CHANGES.items()))

# A physical gesture is only a transfer of custody with a consequential object.
_ASSET = re.compile(
    r"灵石|丹药|法器|灵药|玉简|令牌|秘籍|秘笈|功法|宝物|金币|银币|银票|银子|黄金|"
    r"资金|订单|股份|股权|现金|盐引|存款|货款|预付款|定金|押金|欠条|借据|债券|"
    r"合同|地契|房契|账本|账簿|证据|遗嘱|印章|公章|印玺|玉玺|虎符|兵符|兵权|"
    r"诏书|密信|信物|手令|密钥|钥匙|地图|图纸|戒指|宝石|项链|神器|圣物|卷轴|"
    r"长剑|宝剑|飞剑|储物袋|产业|商铺|田产|房产|房子|宅子|老宅|田地|军令|印信|"
    r"城池|通行证|护符|法杖|粮草|军粮|粮食|存粮"
)
_UNCERTAIN = re.compile(
    r"心想|心里|心中|想象|仿佛|似乎|担心|害怕|恐怕|希望|以为|觉得|猜测|听说|据说|传闻|"
    r"说过|说道|问道|如果|假如|要是|万一|一旦|或许|可能|打算|准备|计划|即将|将要|"
    r"心头|脑海|盼望|渴望|怀疑|预感|想过|幻想|好像|也许|假若|似要|就要|将会|未必|不敢|差点|险些|"
    r"没有|并未|未曾|不会|不曾|没能|尚未|未能|想要|想起|梦见|想到了?|念头|怀念|不禁|"
    r"并非|不可能|不许|拒绝|不肯|若是|倘若|以免|不愿|生怕|不想|想必|快要|将于|差一点|本该|本想|但愿|料想|盼着|难道|似的|猜想|想来|为了|以便|想去|"
    r"能否|是否|听闻|据传|谣言|声称|扬言|说要|想让"
)
_REPORTED = re.compile(
    r"心想|心里想|心中想|想到|担心|以为|假如|倘若|如果|万一|听说|据说|传闻|盼望|生怕|猜测|说过|问道|念头"
)
_SCENERY = re.compile(
    r"^(?:.*的)?(?:晨光|阳光|月光|光线|霞光|灯光|烛光|暮色|夜色|薄雾|雾气|云雾|乌云|"
    r"夜风|春风|秋风|曙光|朝阳|夕阳|暮光|风声|雨声|寒风|微风|清风|冷风|海风|山风|雨水|雨滴|雪花|落叶|阴影|空气|天色|天空|星光)"
)
# Titles can be part of the subject phrase. Never carry a name into a later clause.
_ROLE = re.compile(
    r"副?(?:主帅|副将|大帅|都督|王妃|皇后|太子|皇帝|修女|"
    r"厂长|经理|总裁|主任|队长|局长|会长|掌柜|将军|大人|统领|将领|大将军|前锋|"
    r"(?:水手|船|舰|侍卫|卫队|骑士|军团|团|营|连|排|班)长|骑士|公爵|侯爵|伯爵|国王|王子|公主|法师|大祭司|祭司|执法长老|长老|"
    r"宗主|掌门|师兄|师姐|师弟|师妹|峰主|校长|医生|教授|老板|董事长|县令|太守|总督)"
)
_RELATIVE = re.compile(
    r"^(?:亲生|亲|同父异母的|同母异父的|小|大|二|三)?(?:妹妹|姐姐|弟弟|哥哥|兄长|"
    r"父亲|母亲|女儿|儿子|妻子|丈夫|未婚[夫妻]|妻|夫|儿|女|师父|师傅|师尊|徒弟|"
    r"弟子|好友|朋友|同伴|同学|同事|搭档|助手|助理|秘书|管家|老仆|侍卫|护卫|部下|"
    r"副手|部将|副官|家臣|亲信|侄子|侄女|外甥|上司|雇主|老板|恋人|爱人|表[兄弟姐妹]|堂[兄弟姐妹]|[兄弟姐妹])"
)
_POSSESSIVE = re.compile(r"^(?:[他她]|[\u3400-\u9fff·]{2,8}?)的")
_SUBJECT_SUFFIX = re.compile(
    r"(?:当场|随后|如今|当即|就此|终于|首次|第一次|当众|立刻|私下|正式|已经|"
    r"昨夜|昨晚|当天|当晚|最终|被|已|曾|突然|亲自|亲手|成功|随即|一举|连夜|宣布|不幸)*$"
)
_ADJUNCT = re.compile(
    r"(?:(?:在|从|于)[\u3400-\u9fff]{1,8}(?:时|中|前|后|里|内|外)|"
    r"(?:借着|带着|率领)[\u3400-\u9fff]{2,6}|左臂|右臂)"
)
_CONNECTOR = re.compile(r"^(?:随后|终于|并且|并(?!未|非|不)|又|也(?!许)|同时|此时|突然|原来(?!是)|然而|随即|接着|于是|却|才(?!是))")
_UNKNOWN_ACTORS = {
    "有人", "众人", "大家", "他们", "她们", "我们", "你们", "自己", "对方",
    "主角", "那人", "此人", "少年", "少女", "男子", "女子", "年轻人",
    "明天", "今天", "昨天", "突然", "终于", "随后", "当时", "一阵风", "一缕风",
    "隔天", "上面", "里面", "原来", "自此", "从此", "自此以后", "当众", "当场", "所有人",
}
MAX_CANDIDATES = 100
_YEAR_PATTERN = re.compile(r"(?<!\d)([1-9]\d{1,2}|1\d{3}|20\d\d|2100)(?=年)")


def text_sha256(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _outside_quotes(text: str) -> Iterator[int]:
    """Yield original code-point positions, resetting unmatched quotes at each paragraph."""
    closing: list[str] = []
    for i, char in enumerate(text):
        if char in "\r\n\u2028\u2029":
            closing.clear()
        elif closing and char == closing[-1]:
            closing.pop()
            continue
        elif char in _QUOTES:
            closing.append(_QUOTES[char])
            continue
        if not closing:
            yield i


def sentence_spans(body: str, *, max_excerpt_characters: int = 1_200) -> list[TextSpan]:
    spans: list[TextSpan] = []
    cursor = 0

    def append(stop: int) -> None:
        raw = body[cursor:stop]
        start = cursor + len(raw) - len(raw.lstrip())
        excerpt = raw.strip()[:max_excerpt_characters].rstrip()
        if len(excerpt) >= 2:
            spans.append(TextSpan(start, start + len(excerpt), excerpt))

    for i in _outside_quotes(body):
        if body[i] in _SENTENCE_ENDS + "\r\n\u2028\u2029":
            append(i + 1)
            cursor = i + 1
    append(len(body))
    return spans


def _narration(excerpt: str) -> str:
    # Keep a boundary between the two sides of a quotation. Joining them can
    # turn the speaker and a later event into a single invented statement.
    parts: list[str] = []
    previous = -1
    for i in _outside_quotes(excerpt):
        if parts and previous != i - 1:
            parts.append("，")
        parts.append(excerpt[i])
        previous = i
    return "".join(parts).strip(" ，,：:、")


def _registered_name(
    phrase: str, names: tuple[str, ...], *, allow_adjunct: bool = False,
) -> str | None:
    """A title may qualify a registered name, but cannot establish a new one."""
    title = _ROLE.match(phrase) or _RELATIVE.match(phrase)
    starts = (0, title.end()) if title else (0,)
    for start in starts:
        for name in names:
            if not phrase.startswith(name, start):
                continue
            rest = phrase[start + len(name):]
            if not rest or (
                allow_adjunct and (_SUBJECT_SUFFIX.fullmatch(rest) or _ADJUNCT.fullmatch(rest))
            ):
                return name
    return None


def _subject(prefix: str, names: tuple[str, ...]) -> str | None:
    """Only the beginning of this predicate's own clause can supply its subject."""
    if not prefix or re.search(
        r"看[到见着]|目睹|听[到见]|见证|告诉|眼看|得悉|得报|传来|获知|知道|注意到|关于|"
        r"与|和|跟|、|让|使|命令|下令|目送|发现|得知|亲眼|亲耳", prefix
    ):
        return None
    owner = _POSSESSIVE.match(prefix)
    if owner:
        owned = prefix[owner.end():]
        title = _RELATIVE.match(owned) or _ROLE.match(owned)
        if not title:
            return None
        prefix = owned[title.end():]
    prefix = re.sub(r"被(?:[\u3400-\u9fff]{0,4}(?:廷|府|院|司|局|署|军|派|门|公司|议会))$", "", prefix)
    return _registered_name(prefix, names, allow_adjunct=True)


def _modifier(match: re.Match[str]) -> bool:
    """Changes inside a noun phrase are not predicates of this clause."""
    before, after = match.string[:match.start()], match.string[match.end():]
    return bool(
        re.match(r"^(?:了|过|着)?(?:的|通知|消息|公告|文件|证明|申请|协议|合同|名单|传闻|计划|报告|手续)", after)
        or (match.lastgroup == "move" and _ROLE.match(after))
        or (match.lastgroup in {"move", "resource", "rank", "health"}
            and re.search(r"(?:与|跟|同|和)[^，,]*$", before)
            and re.search(_CHANGES["relation"], after))
    )


def _signal(clause: str, dated: bool) -> re.Match[str] | None:
    """Return only supported changes. A mere time, noun or gesture is insufficient."""
    match = next((m for m in _CHANGE.finditer(clause) if not _modifier(m)), None)
    if not match:
        return None
    category, verb = match.lastgroup, match[0]
    before, after = clause[:match.start()], clause[match.end():]
    # 衣袖 and 嘴角 are usually incidental, except inside a literal blood trail.
    if _ROUTINE.search(clause) and not (match["bleeding"] and not before and not after):
        return None
    if (
        _SCENERY.search(clause) or _UNCERTAIN.search(before)
        or category == "health" and re.match(r"^(?:了|过)?(?:.{0,4}[年月天])?的", after)
        or re.search(r"(?:未|没|不|将|想|要|会|拟|欲|若|能)(?:能|曾|再|被)?$", before)
        or re.search(r"或许|也许|也说不定|也未可知|的可能性|想想而已|的念头", after)
        or re.search(r"假设成立|条件成立|推论成立|理由成立|死亡的?(?:气息|阴影|恐惧|味道)", clause)
        or re.search(r"^(?:失败|不成|的话|的可能|的消息|的念头|的打算|的传闻)", after)
    ):
        return None
    if category == "knowledge" and re.search(r"心情|勇气|信心|希望|的意思|的心思|为何|道理", after):
        return None
    if category == "knowledge" and re.match(
        r"^了?(?:[那这]?一切|自己|道理|得太晚|心意|他的话|她的话|什么|答案|过来|如何|为什么|窗外|天色|天亮|雨|风)", after
    ) and not _CHANGE.search(after):
        return None
    if category == "memory" and verb == "记得" and not (
        re.search(r"前世|未来|预言|上一世|上辈子|前生|当年", after) or _TIME.search(after)
        or _CHANGE.search(after)
    ):
        return None
    if category == "move":
        if not after.removeprefix("了") and verb in {"离开", "进入", "回到", "来到"} and not dated:
            return None
        if re.match(r"了?(?:窗前|窗边|桌边|桌旁|床边|椅子|房间|门口|屋里|身旁|面前|座位|原地|梦|沉思|脑海|视线|状态|回忆|耳中|眼帘|心|思绪|睡眠|视野|黑暗)", after):
            return None
        if verb in {"走进", "登上", "踏进", "赶到", "进了"} and not re.search(
            r"城|镇|村|县|山|关|岛|京|府|州|国|港|门派|宗|王[都位]|大陆|境|地宫|皇宫|秘境|基地|边界|战场", after
        ):
            return None
    if category == "role" and re.match(r"(?:一片|一道|一团|一条线|习惯|笑话|可能|泡影|现实|过去|回忆|定局)", after):
        return None
    if category == "rank" and re.search(r"突破了?(?:云|雾|夜|防线|包围|封锁|天际)", clause):
        return None
    if category == "resource":
        if re.match(r"了?(?:知觉|耐心|信心|希望|勇气|平衡|兴趣|笑容|视线|消息|回答|回应|允许|色彩|颜色|温度|理智|冷静|力气|光泽)", after):
            return None
        if verb in {"收到", "收下", "递给", "接过", "交给", "交出", "归还", "送给", "带走", "转入"} and not (
            _ASSET.search(clause) or _AMOUNT.search(clause)
        ):
            return None
    if category == "custody" and (
        not _ASSET.search(before) or verb == "收入" and not after
        or after.endswith(("手里", "手中", "怀里", "怀中"))
    ):
        return None
    if category == "timed" and not dated:
        return None
    if category == "thread" and not re.search(
        r"隐瞒|尚未|未解|失踪|追查|瞒着|查到|留下|出现|藏着|藏有|浮出|揭|牵涉", clause
    ):
        return None
    return match


def _summary(text: str, focus: int = 0) -> str:
    """Return a continuous excerpt, including the lead-in of an elliptical clause."""
    if len(text) <= 80:
        return text
    left = 0
    for boundary in re.finditer(r"[，,：:]", text[:focus]):
        if focus - left >= 80:
            left = boundary.end()
    if focus - left >= 80:
        left = max(0, focus - 40)
    right = left + 80
    if right < len(text):
        end = max(text.rfind(c, focus + 1, right + 1) for c in "，,：:")
        if end > focus:
            right = end
    return text[left:right].strip()


def _event(text: str, span: TextSpan, year: int | None, focus: int = 0) -> ExtractedCanonCandidate:
    year_match = _YEAR_PATTERN.search(text)
    summary = _summary(text, focus)
    return ExtractedCanonCandidate("timeline_event", summary, summary, {
        "layer": "novel",
        "event_year": int(year_match[1]) if year_match else year,
        "title": summary,
        "summary": text if len(text) <= 1_000 else summary,
    }, span)


def _location(value: str) -> bool:
    return bool(
        re.fullmatch(r"[\u3400-\u9fff·]{2,12}", value)
        and not _CHANGE.search(value) and not _ROUTINE.search(value)
        and not re.search(
            r"的|着|了|去|来|把|将|被|并|后|前往|寻找|找|见|拜|救|投|追|赶|为|要|开始|准备|"
            r"参加|会合|会面|求|办|执行|迎|躲|接|住|探|打|买|卖|取|送|领|攻|向|与|跟|和|之时", value
        )
        and (len(value) == 2 or value.endswith(tuple(
            "城镇村县山关岛京府州国港宗都殿塔院营宫楼寺堡口派陆境地界场原谷头庭门馆庄寨郡海江湖厂库"
        )))
    )


def _typed_fact(
    span: TextSpan, change: re.Match[str], names: tuple[str, ...], year: int | None,
) -> ExtractedCanonCandidate | None:
    """Payload fields are extracted solely from the matched clause."""
    if not names:
        return None
    text = span.excerpt
    category, verb = change.lastgroup, change[0]
    clause = change.string
    before, after = clause[:change.start()], clause[change.end():]
    pair = re.fullmatch(r"(.+?)(?:与|跟|和|同)(.+)", before) if category == "relation" else None
    actor = _subject(pair[1] if pair else before, names)
    if not actor or len(actor) > 120 or len(clause) > 500:
        return None

    def fact(kind: CanonKindValue, subject: str, **payload: object) -> ExtractedCanonCandidate:
        summary = _summary(text, text.index(clause) + change.end() - 1)
        return ExtractedCanonCandidate(kind, subject, summary, payload, span)

    if category in {"thread", "truth"}:
        return fact("story_thread", clause[:120], title=clause[:80], status="open", summary=clause)
    if category == "knowledge" and after:
        return fact("character_knowledge", actor, character_name=actor, knowledge=after)
    if category == "memory":
        year_match = _YEAR_PATTERN.search(clause)
        return fact("future_knowledge", actor, holder_name=actor, knowledge=clause,
                    confidence="likely", event_year=int(year_match[1]) if year_match else year)
    if pair:
        target = _registered_name(pair[2], names)
        if target and target != actor and len(actor) + len(target) < 240:
            return fact("relationship", f"{actor}→{target}", source_name=actor,
                        target_name=target, relation_type=verb, summary=clause)
    if category in {"health", "decision", "role"}:
        if re.search(r"(?:把|将|令|让|使|替)[^，,]{1,10}$", before.partition(actor)[2]):
            return None
        state = clause.partition(actor)[2]
        return fact("character_state", actor, character_name=actor, state=state or verb, change=clause)
    if category == "rank":
        rank = after.lstrip("了到至") or re.sub(
            r"^(?:踏入|进入|跨入|迈入|跻身|升到)|(?:已成|成功)$", "", verb
        )
        if not re.fullmatch(
            r"(?:炼气|筑基|金丹|元婴|结丹|化神|渡劫|飞升|[\u3400-\u9fff\d]{1,14}(?:境界|境|期|阶|层|级|段|重|圆满))",
            rank,
        ) or re.search("的|了|着|枚|颗|瓶|把|被|将", rank) or _CHANGE.search(rank):
            return None
        system = "魔法" if "魔法" in clause else "修炼" if re.search(
            r"境|修为|突破|灵力|筑基|金丹|渡劫|炼气|元婴", clause
        ) else "能力"
        return fact("progression", actor, character_name=actor, system=system,
                    rank=rank, change=clause)
    if category == "move":
        location = after.removeprefix("了")
        if _location(location):
            return fact("location_state", actor, subject_name=actor, location=location, movement=verb)
    if category == "resource":
        if "被" in before or verb.startswith("被") or verb in {
            "递给", "交给", "交出", "分给", "赐给", "赏给", "卖给", "转给", "移交", "赠给", "送给", "归还",
            "到账", "入账", "汇入", "转入", "换来", "换得", "换取",
        }:
            return None
        resource = re.sub(
            rf"^(?:最后)?{_NUMBER}(?:枚|件|份|张|把|套|袋|箱|成|颗|块|本|卷|瓶|笔|斤|元)?", "",
            after.removeprefix("了"),
        )
        if _ASSET.fullmatch(resource):
            return fact("resource_state", f"{actor}:{resource}", owner_name=actor,
                        resource_name=resource, delta=verb, state=clause)
    return None


def _facts(
    span: TextSpan, names: tuple[str, ...], year: int | None,
) -> Iterator[tuple[int, ExtractedCanonCandidate]]:
    text = span.excerpt
    narration = _narration(text)
    if not narration or narration.endswith(("？", "?")) or re.match(
        r"^(?:如果|假如|倘若|要是|万一|一旦|若是)", narration,
    ):
        return
    clauses = [c.strip() for c in re.split(r"[，,：:]", narration.rstrip(_SENTENCE_ENDS)) if c.strip()]
    dated = bool(_TIME.search(narration))
    signals: list[re.Match[str]] = []
    speculative = False
    for i, raw in enumerate(clauses):
        contrast = raw.startswith(("但", "却", "然而", "可是", "结果", "没想到"))
        previous = clauses[i - 1] if i and not contrast else ""
        reported = _REPORTED.search(previous)
        if contrast:
            speculative = False
        elif reported or _INJURY_DOUBT.search(previous):
            speculative = True
        clause = _CONNECTOR.sub("", raw)
        change = _signal(clause, dated)
        if not change or reported or re.fullmatch(
            r"(?:有人|众人|大家|他们|她们|那人|对方)(?:受伤了?|决定.{0,4})", clause,
        ):
            continue
        if change["injury"]:
            # A blood trail may continue a hypothetical injury across commas.
            # Don't promote a fragment when the whole claim exceeds the summary limit.
            prefix = clause[:change.start()]
            if (len(text) > 1_200 or speculative or _INJURY_DOUBT.search(prefix)
                    or _INJURY_SCENERY.search(prefix)):
                continue
            # The person before 把 may be the attacker. Keep the sentence intact
            # without inferring a patient from that prefix.
            event = _event(text, span, year, text.index(clause) + change.end() - 1)
            yield 0, replace(event, summary=text)
            return
        if change.lastgroup in {"decision", "knowledge"} and i == len(clauses) - 1 and (
            clause.endswith(change[0]) or clause.removesuffix("了").endswith(change[0])
        ):
            continue
        signals.append(change)
    if not signals:
        return

    # The sentence owns the claim. Split only a pair of independently typed
    # clauses with different explicit subjects, never two predicates of one actor.
    change = signals[0]
    item = _typed_fact(span, change, names, year)
    if item and len(signals) == len(clauses) == 2 and text == narration:
        other = _typed_fact(span, signals[1], names, year)
        if other and _actor_key(item) != _actor_key(other):
            boundary = re.search(r"[，,：:]", text)
            assert boundary is not None
            for claim, original in ((item, text[:boundary.start()]), (other, text[boundary.end():])):
                yield _priority(claim), replace(claim, summary=_summary(original.strip()))
            return
    if item:
        yield _priority(item), item
    else:
        important = any(c.lastgroup in {"event", "outcome", "timed", "health", "control"}
                        for c in signals)
        yield 0 if important else 3, _event(
            text, span, year, text.index(change.string) + change.end() - 1,
        )


def _actor_key(item: ExtractedCanonCandidate) -> object:
    return item.payload.get("source_name") or item.payload.get("owner_name") or item.subject_key


def _priority(item: ExtractedCanonCandidate) -> int:
    if item.kind == "character_state":
        return 1 if re.search(_CHANGES["decision"], str(item.payload["state"])) else 0
    if item.kind in {"progression", "future_knowledge", "relationship"}:
        return 0
    return 2 if item.kind == "location_state" else 1


# The second layer looks for grammatical evidence of a result, not a vocabulary
# of events. Keep the entire sentence so an implied subject stays in context.
_RESULT = re.compile(
    r"了|被|把|已|成|出|给|为|入|到|过|尽|断|完|回|至|于|"
    r"(?<![路街墙树地桌手身脸边头岸楼门窗山屋廊檐天床纸])(?:上|下)|"
    r"不再|再也|从此|改由|归于|原来|不在|只剩|仅剩|不复|自称|只余|改为|从未"
)
_QUANTITY = re.compile(
    rf"{_NUMBER}(?:万|亿|年|月|日|天|倍|成|%|％|人|名|户|座|套|间|里|亩|支|枚|卷|册|"
    r"件|门|艘|辆|匹|箱|石|斤|两|元|钱|份|层|阶|级|次|道|城|万贯)"
)
_ATMOSPHERE = re.compile(
    r"风声|雨声|水声|钟声|脚步声|笑声|鸟鸣|狗叫|回声|驼铃|轰鸣|晨钟|灯火|灯影|炉火|"
    r"烛火|火光|月亮|星星|月色|阳光|天光|光影|影子|雾气|云层|水滴|烟尘|落日|余晖|"
    r"照亮|吹过|吹得|飘过|飘落|洒在|弥漫|散去|拂过|划过|晃动|摇曳|寂静|安静|夜深|"
    r"积雪|飞雪|雪片|树影|树梢|树叶|枝头|冰凌|太阳|日光|星光|水面|湖面|水波|涟漪|"
    r"山色|云彩|晚霞|露水|露珠|薄雾|细雨|雨丝|雨点|雨停|花瓣|草叶|溪水|小溪|"
    r"蝉鸣|虫鸣|犬吠|乌鸦|鸟叫|鸟儿|飞过|掠过|落在|挂在|映在|吹动|风吹|天亮|天黑|"
    r"(?:起|刮|下|落|飘|停)(?:了|起|着|过)?(?:一场|一阵|大|小|细|阵|暴|狂|北)?(?:雨|风|雪)|"
    r"(?:风|雨|雪)(?:依然|仍然|仍|还)?(?:在|不停地)(?:吹|刮|下|落)|"
    r"雨珠|水珠|黄叶|灯笼|炭火|发亮|透亮|闪闪|吱呀|沙沙|簌簌|响了.{0,3}声|"
    r"([\u3400-\u9fff]{1,2})\1(?:地|作)?(?:响|叫|鸣)|"
    r"(?:窗|玻璃|镜面|杯壁).{0,6}(?:蒙|起|结|覆).{0,4}(?:雾|霜|水汽)|"
    r"传来|传出.{0,8}声|回荡|滴落|朦胧|斑驳|渐渐|黯淡|忽明忽暗|消散|静悄悄|"
    r"^(?:那|这|阵|远处|窗外|屋外|一阵|一缕|一片|大|小|冷|细|微|夜|暴|狂|一场|昨天的)*"
    r"(?:风|雨|雪|雾|云|雷|月光|夜色|天色|天边|夜幕|天空|夜更|暮色|空气|茶|灯)"
)
_ROUTINE = re.compile(
    r"说|问|答道|回答|解释|开口|低语|语气|声音|喊|嘀咕|自言自语|笑|皱|神色|目光|眼神|眼睛|眼泪|"
    r"脸色|嘴角|眉头|点头|摇头|摇了摇|点了点|抬头|低头|抬起|低下|垂下|抬眼|闭眼|睁开|"
    r"叹|沉默|愣|发呆|心跳|心头|心里|脑中|情绪|紧张|害怕|不安|激动|想[着了]|沉思|回忆|"
    r"转身|回头|转过|站起|坐下|起身|蹲下|伸手|挥手|握紧|攥|擦了|拢到|拍了|敲了|"
    r"端起|拿起|放下|放回|抿了|喝了|喝完|吃了|吃完|杯子|茶[杯水盏壶]|拨旺|拧开|"
    r"看了|看向|望着|望向|盯着|瞥|打量|扫了|环顾|磕了|鞠躬|插回|推开|关上|打开门|"
    r"迈[出开]|脚步|退了|走[到向近过了开出进回上]|来到了?|靠近|路过|经过|房间|窗前|桌边|座位|"
    r"叫住|还在擦|假设|推论|条件成立|理由成立|遇到了?|摔门|倒过来|倒出|趴在|拂袖|撂下|"
    r"勒住|盖住|涌过|淹没了?声音|穿过|亮起|响起|涌动|亮了|暗了|沉了|凉了|"
    r"酒[杯壶盏]|杯[沿盖口]|椅背|椅子|衣[袖角襟]|发丝|茶几|碗筷|筷子|帘子|窗帘|"
    r"(?:折|叠|卷|收|塞|装|放|揣)(?:好|回|进|入|到)了?(?:内袋|衣袋|口袋|袖口|兜里|抽屉|背包)|"
    r"折好|叠好|折了|折起来|摇了|举起|挪了|收起|揉了|拢了|捋了|摸到|低声|吸了|呼出|吐了|口气|"
    r"(?:折|叠|挽|掀|卷|拎|捧|托|拾|垫)起了?|(?:退|迈|挪|跨|踏).{0,4}步|"
    r"(?:站|坐|蹲|跪|爬|跳)了?起|伸了|起了身|眨眼|眨了|抬手|停了|停住|加快|"
    # Only a small everyday purchase with no stated amount before the verb.
    rf"^(?![^买]*{_NUMBER})[\u3400-\u9fff·]{{1,5}}(?:顺手|随手|又)?买了[一两几12]小?"
    r"(?:包|袋|盒|杯|碗|串|瓶)(?:零食|点心|饼干|糖果|瓜子|花生|茶|水)?$|"
    r"(.)(?:了|一)\1"
)
_GESTURE = re.compile(
    r"^[他她我你](?:又|随手|顺手)?(?:把|将|用|拿)(?:自己的?|一根|那根)?"
    r"(?:头发|长发|辫子|发辫|发髻|手指|指尖|指头|手帕|毛巾|梳子|铅笔)"
    r".{0,8}(?:(?:扎|挽|梳|拢|捋|拨|揉|擦|抹|摆|挪)(?:起了?来|好|开|回去|到耳后)|"
    r"(?:画|划|敲|揉|擦|抹|摆|挪)了?[一两几]?(?:个?圈|下|遍|条线))$"
)
_NO_SUBJECT = re.compile(
    r"^(?:又|并|而|只|却|便|才|都|早已|已经|被|把|在|从|对着|向着|为了|于是|随后|"
    r"接着|忽然|接下来|直到|再也|不再|一阵|有人|众人|大家|所有人|谁|仿佛|像|好似|似乎)"
)


def _possible_change(span: TextSpan, year: int | None) -> ExtractedCanonCandidate | None:
    raw = span.excerpt
    if (
        any(q in raw for q in _QUOTES) or raw.endswith(("?", "？"))
        or re.search(r"如果|假如|倘若|要是|万一|一旦|若是|心想|以为|盼着|听说|据说|传闻|也许|也说不定|好像|仿佛|似乎", raw)
    ):
        return None
    clauses = re.split(r"[，,：:]", raw.rstrip(_SENTENCE_ENDS))
    dated = len(clauses) > 1 and bool(_TIME.search(clauses[0]))
    for i, part in enumerate(clauses):
        clause = part.strip()
        if (
            len(clause) < 4 or _NO_SUBJECT.match(clause) or _UNCERTAIN.search(clause)
            or _SCENERY.search(clause) or _ATMOSPHERE.search(clause) or _ROUTINE.search(clause)
            or _GESTURE.match(clause)
            or not re.match(r"[\u3400-\u9fffA-Za-z]{2}", clause)
            or re.match(r"^(?:突然|慢慢|默默|轻轻|悄悄|缓缓|不由|连忙|立刻|顺手|终于|猛地)", clause)
            or re.search("明白了?$", clause) or _TIME.fullmatch(clause) or (i == 0 and dated and len(clause) < 9)
        ):
            continue
        if (
            _RESULT.search(clause, 1 if clause.startswith(("他", "她")) else 2)
            or _QUANTITY.search(clause, 2) or (i == 1 and dated)
        ):
            return replace(_event(raw, span, year, raw.index(clause)), uncertain=True)
    return None


def extract_canon_candidates(
    body: str,
    *,
    default_event_year: int | None = None,
    character_names: Sequence[str] = (),
) -> list[ExtractedCanonCandidate]:
    """Keep the last state per subject, then order changes by impact and source position."""
    registered = set(filter(None, character_names)) - _UNKNOWN_ACTORS
    names = tuple(sorted(registered, key=lambda name: (-len(name), name)))
    latest: dict[tuple[str, str], tuple[int, ExtractedCanonCandidate]] = {}
    for span in sentence_spans(body, max_excerpt_characters=4_000):
        facts = list(_facts(span, names, default_event_year))
        if not facts:
            clue = _possible_change(span, default_event_year)
            if clue:
                facts.append((4, clue))
        for rank, item in facts:
            key = item.kind, item.subject_key.casefold()
            if item.kind == "character_state" and key in latest:
                # The ledger has a single current state per person. Preserve an
                # independent earlier change (e.g. injury before appointment).
                _, old = latest[key]
                previous = _CHANGE.search(str(old.payload["state"]))
                current = _CHANGE.search(str(item.payload["state"]))
                if previous and current and previous.lastgroup != current.lastgroup:
                    event = _event(old.summary, old.evidence, default_event_year)
                    latest[event.kind, event.subject_key.casefold()] = 1, event
            latest[key] = rank, item

    ordered = sorted(latest.values(), key=lambda x: (x[0], x[1].evidence.start_char))
    return [item for _, item in ordered[:MAX_CANDIDATES]]


def _text_metrics(value: str) -> dict[str, float | int]:
    length = len(value)
    paragraphs = [item.strip() for item in value.splitlines() if item.strip()]
    sentences = sentence_spans(value)
    dialogue_characters = sum(
        len(item)
        for item in re.findall(r"[“\"]([^”\"]+)[”\"]", value)
    )
    return {
        "characters": length,
        "paragraphs": len(paragraphs),
        "average_paragraph_characters": round(
            length / max(1, len(paragraphs)),
            3,
        ),
        "average_sentence_characters": round(
            length / max(1, len(sentences)),
            3,
        ),
        "dialogue_ratio": round(dialogue_characters / max(1, length), 4),
        "emphasis_ratio": round(
            sum(value.count(mark) for mark in "！？!?") / max(1, length),
            4,
        ),
    }


def extract_preference_candidates(
    candidate_body: str,
    final_body: str,
) -> list[ExtractedPreferenceCandidate]:
    """Describe editing tendencies as metrics and compact rules, never a historical diff."""

    if candidate_body == final_body:
        return []
    before = _text_metrics(candidate_body)
    after = _text_metrics(final_body)
    metrics: dict[str, float | int] = {
        f"candidate_{key}": value for key, value in before.items()
    }
    metrics.update({f"final_{key}": value for key, value in after.items()})
    length_ratio = int(after["characters"]) / max(1, int(before["characters"]))
    results: list[ExtractedPreferenceCandidate] = []
    if length_ratio <= 0.88:
        results.append(
            ExtractedPreferenceCandidate(
                dimension="pacing",
                compact_rule="在不丢失因果的前提下压缩解释与重复信息，让情节更快进入结果。",
                confidence=0.68,
                comparison_metrics={**metrics, "length_ratio": round(length_ratio, 4)},
            )
        )
    elif length_ratio >= 1.12:
        results.append(
            ExtractedPreferenceCandidate(
                dimension="pacing",
                compact_rule="关键转折需要补足动作、因果与即时反应，不要只用概述跳过。",
                confidence=0.68,
                comparison_metrics={**metrics, "length_ratio": round(length_ratio, 4)},
            )
        )
    paragraph_ratio = float(after["average_paragraph_characters"]) / max(
        1.0,
        float(before["average_paragraph_characters"]),
    )
    if paragraph_ratio <= 0.82:
        results.append(
            ExtractedPreferenceCandidate(
                dimension="paragraphing",
                compact_rule="高信息密度段落要拆短，用段落切换强化动作和读者停顿。",
                confidence=0.62,
                comparison_metrics={**metrics, "paragraph_length_ratio": round(paragraph_ratio, 4)},
            )
        )
    dialogue_delta = float(after["dialogue_ratio"]) - float(before["dialogue_ratio"])
    if abs(dialogue_delta) >= 0.06:
        results.append(
            ExtractedPreferenceCandidate(
                dimension="dialogue_density",
                compact_rule=(
                    "重要冲突优先通过人物对话交锋呈现。"
                    if dialogue_delta > 0
                    else "避免让对白挤占叙事，用动作和结果承载信息。"
                ),
                confidence=0.64,
                comparison_metrics={**metrics, "dialogue_ratio_delta": round(dialogue_delta, 4)},
            )
        )
    sentence_ratio = float(after["average_sentence_characters"]) / max(
        1.0,
        float(before["average_sentence_characters"]),
    )
    if len(results) < 3 and (sentence_ratio <= 0.8 or sentence_ratio >= 1.25):
        results.append(
            ExtractedPreferenceCandidate(
                dimension="sentence_style",
                compact_rule=(
                    "动作与转折处倾向短句，减少多层修饰。"
                    if sentence_ratio < 1
                    else "关键情绪处允许更完整的复句铺陈，但保持主语清晰。"
                ),
                confidence=0.58,
                comparison_metrics={**metrics, "sentence_length_ratio": round(sentence_ratio, 4)},
            )
        )
    return results[:3]
