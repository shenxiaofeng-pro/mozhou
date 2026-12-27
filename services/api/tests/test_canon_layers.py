import json
from pathlib import Path

import pytest
from test_canon_extractor import _REVIEW_CHAPTERS, _assert_registered_fields

from app.canon_reconciliation.extractor import extract_canon_candidates

CHAPTERS = [
    ("""夜里十一点，赵敏把离职申请推到江澈面前。
“想清楚了？”江澈问。“想清楚了。”
江澈在申请上签了字，又从抽屉里取出一张卡，说是她应得的那份。
第三天，恒泰银行抽回了两千万贷款，工地当天就停了。
江澈把名下的两套房子都抵押了出去，换回八百万现金。
他在旧档案里看到了那份补充协议，原来地皮从来就不在公司名下。
周末的股东会上，江澈以百分之五十一的票数罢免了董事长韩东升。
韩东升摔门而去，临走前撂下一句：“咱们法庭见。”
江澈的妹妹江月被确诊为肾衰竭，住进了市一院。""", [
        ("赵敏", "离职"), ("抽回", "两千万", "工地"), ("抵押", "两套", "八百万"),
        ("地皮", "不在公司名下"), ("罢免", "韩东升"), ("江月", "肾衰竭", "市一院"),
    ]),
    ("""开皇九年正月，韩擒虎夜渡采石，守军尽醉。
顾长风蹲在船头，把湿透的靴子倒过来，倒出半靴江水。
“先生，前面就是建康。”
城破那日，陈叔宝躲进了景阳殿的枯井，被隋军用绳子拖了上来。
晋王任命顾长风为行军司马，命他清点府库图籍。
顾长风私下扣住了三卷水道图，没有上报。
高颎斩张丽华于青溪，晋王因此恨上了高颎。
顾长风的老仆福伯染上时疫，没熬过二月。
他向晋王求来一道赦令，保下了乌衣巷谢家满门。""", [
        ("韩擒虎", "渡采石"), ("陈叔宝", "隋军", "拖"), ("顾长风", "行军司马"),
        ("扣住", "水道图"), ("斩张丽华", "晋王", "恨上"), ("福伯", "没熬过"),
        ("赦令", "谢家"),
    ]),
    ("""晨钟过了三响，雾还没散。
宁缺一脚踏空，坠下断魂崖。
再醒来时，他体内的灵根已经被人挖走，丹田空得像一口枯井。
守崖的哑婆喂了他一碗黑汤，教他一门不用灵根的功法，叫《吞岳经》。
半年后，宁缺以凡人之躯搬动了镇山石。
大师兄楚天阔迎娶了他的未婚妻沈霜，并接掌了掌门印信。
宁缺潜回宗门，偷走了供在祖师堂的半截骨剑。骨剑认主，剑灵自称阿罪。
哑婆为他挡下天雷，魂飞魄散。
“我会回来的。”宁缺对着山门磕了三个头。""", [
        ("宁缺", "坠下"), ("灵根", "挖走"), ("教他", "吞岳经"), ("搬动", "镇山石"),
        ("楚天阔", "沈霜", "接掌"), ("偷走", "骨剑"), ("骨剑", "认主"), ("哑婆", "魂飞魄散"),
    ]),
    ("""酒馆的炉火快熄了，莉娅还在擦那把匕首。
三天前，维恩王国向帝国递交了降书，边境六城尽数割让。
莉娅的雇主换了人：付钱的不再是王后，而是那位从不露面的主教。
她在地窖里找到了失踪两年的弟弟，他已经认不出她了。
狼人首领格雷戈尔接受了她的提议，用三十名战士换一座矿山。
“月圆之前，你得把钥匙带来。”格雷戈尔说。
月圆之夜，矮人矿井塌方，唯一的地下通道被堵死。
莉娅喝下了龙血，手臂上长出了细密的鳞片。
老铁匠把铺子留给了学徒，自己参了军。""", [
        ("维恩", "降书", "割让"), ("雇主", "主教"), ("弟弟", "认不出"),
        ("格雷戈尔", "提议", "矿山"), ("矿井", "通道", "堵死"), ("龙血", "鳞片"),
    ]),
]


@pytest.mark.parametrize(("body", "claims"), CHAPTERS)
def test_two_layers_retain_connected_consequences(body: str, claims: list[tuple[str, ...]]) -> None:
    facts = extract_canon_candidates(body)
    for claim in claims:
        assert any(all(word in fact.summary for word in claim) for fact in facts), claim
    assert [f.uncertain for f in facts] == sorted(f.uncertain for f in facts)
    for fact in facts:
        span = fact.evidence
        assert body[span.start_char:span.end_char] == span.excerpt
        if fact.uncertain:
            assert fact.kind == "timeline_event"
            assert fact.summary == span.excerpt


def test_no_fallback_for_dialogue_gestures_or_weather() -> None:
    body = """“你怕吗？”“怕。”“那还去？”
月亮挂在树梢上，像一枚磨旧的铜钱。她把头发拢到耳后，笑了笑。
“以前我也这么想。”他低头喝了口茶，茶早就凉了。
风把窗纸吹得哗哗响，谁也没有再说话。他想，如果那年没有下雪就好了。"""
    assert extract_canon_candidates(body) == []


@pytest.mark.parametrize("names", [(), ("老周",), ("周明", "小李")])
def test_injury_and_bleeding_are_one_first_layer_sentence(names: tuple[str, ...]) -> None:
    sentence = "老周的右手被皮带绞伤了，血顺着袖口往下滴。"
    body = "车间里一片寂静。\n" + sentence
    fact, = [f for f in extract_canon_candidates(body, character_names=names) if not f.uncertain]
    assert fact.summary == fact.evidence.excerpt == sentence
    assert body[fact.evidence.start_char:fact.evidence.end_char] == sentence
    _assert_registered_fields([fact], names)
    if "老周" not in names:
        assert fact.kind == "timeline_event"
        assert fact.payload["summary"] == sentence


@pytest.mark.parametrize("verb", list("绞割砸压烫打砍摔扭划咬抓擦撞夹"))
def test_passive_injury_is_not_attributed_to_the_attacker(verb: str) -> None:
    body = f"老周被小李{verb}伤了。"
    fact, = extract_canon_candidates(body, character_names=("小李",))
    assert not fact.uncertain
    assert fact.kind == "timeline_event"
    assert fact.summary == fact.evidence.excerpt == body


@pytest.mark.parametrize("body", [
    "血顺着袖口往下滴。", "鲜血顺着他的手臂流下来。", "血顺着指缝流了下来。",
    "鲜血顺着衣袖往下滴。", "血顺着嘴角流了下来。",
    "皮带把老周的右手绞伤了。", "小李把老周打伤了。", "老周扭伤了脚踝。",
    "老周摔伤了。", "小李将老周的手打伤了。", "小李打伤了右手。",
    "老周没有躲开，右手被皮带绞伤了，血顺着袖口往下滴。",
    "她担心自己会被割伤，可是老周的手被皮带绞伤了。",
    "车间里只剩下机器的轰鸣，" * 8 + "皮带把老周的右手绞伤了。",
])
def test_injury_and_blood_trails_preserve_the_whole_sentence(body: str) -> None:
    fact, = extract_canon_candidates(body, character_names=("小李",))
    assert not fact.uncertain
    assert fact.summary == fact.evidence.excerpt == body
    assert "character_name" not in fact.payload


@pytest.mark.parametrize("body", [
    "“老周被皮带绞伤了。”小李说。“血顺着袖口往下滴。”",
    "雨水顺着屋檐往下滴。夕阳如血，晚霞从山间流下来。树叶被风吹得沙沙响。",
    "他担心老周被机器夹伤。小李想象着血顺着袖口往下滴的样子。",
    "如果老周被皮带绞伤了，血就会顺着袖口往下滴。要是手被刀割伤怎么办？",
    "老周差点被机器压伤了。老周并没有被咬伤。老周不会被碎玻璃划伤。",
    "假设老周被皮带绞伤了，血顺着袖口往下滴。小李想，老周被机器夹伤了。",
    "小李害怕老周被机器夹伤，血顺着袖口流下来。他想象着老周被皮带绞伤，血顺着手臂往下滴。",
    "晚霞像血顺着山脊流下来。山谷里淅淅沥沥的雨水顺着树叶往下滴。",
    "他心想，老周被皮带绞伤了，血顺着袖口往下滴。老周将被机器压伤。",
    "秋风夹着落叶，一棵松树被巨石砸伤了。",
    "他被告知右手可能被皮带绞伤。小李被提醒要小心被机器夹伤。",
])
def test_injury_language_outside_a_real_change_is_not_first_layer(body: str) -> None:
    facts = extract_canon_candidates(body, character_names=("老周", "小李"))
    assert not [fact for fact in facts if not fact.uncertain]


@pytest.mark.parametrize("names", [(), ("江澈", "顾长风"), ("江月",), ("江澈", "江月", "顾长风", "福伯")])
def test_only_registered_relatives_can_be_the_subject(names: tuple[str, ...]) -> None:
    body = "江澈的妹妹江月被确诊为肾衰竭，住进了市一院。\n顾长风的老仆福伯染上时疫，没熬过二月。"
    facts = extract_canon_candidates(body, character_names=names)
    assert {f.subject_key for f in facts if f.kind == "character_state"} == {"江月", "福伯"}.intersection(names)
    relatives = zip(("江月", "福伯"), body.splitlines(), strict=True)
    assert {f.summary for f in facts if f.kind == "timeline_event"} == {
        line for relative, line in relatives if relative not in names
    }
    assert all(f.subject_key not in {"顾长风", "江澈"} for f in facts)
    unknown = extract_canon_candidates("江澈的妹妹被捕，住进了市一院。", character_names=names)
    assert unknown and all(f.kind == "timeline_event" and "江澈的妹妹" in f.summary for f in unknown)


def test_sensory_description_with_result_markers_is_not_a_plot_change() -> None:
    body = """街道上的积雪已经融化了。树影被风吹散，远处传来了几声犬吠。夜深了，路灯在雨中亮了一盏又一盏。
她把茶杯放到桌上，侧过脸去。男人靠在椅背上，举起了酒杯。她吸了口气，手摸到了发烫的杯沿。
夕阳落到了山的另一边，乌鸦飞过屋檐。门外传来了脚步声。她捋了捋鬓角，慢慢站了起来。
小溪的水渐渐涨了起来，屋檐下的冰凌被太阳照得发亮。星光落进了湖里，草丛里传出虫鸣声。
巷子里落了雨，青石板被洗得发亮。屋外起了风，破旧的木门吱呀响了一声。
王岳折起了手里的信，往前走了两步。两人都没有开口，窗外的雨还在下。"""
    assert extract_canon_candidates(body) == []


def test_observer_and_group_are_not_single_character_states() -> None:
    body = "李明亲眼看到王五重伤。\n赵辉与许云双双失踪。"
    facts = extract_canon_candidates(body, character_names=["赵辉", "李明"])
    assert {c.summary for c in facts} == set(body.splitlines())
    assert all(c.kind == "timeline_event" for c in facts)


def test_surnames_that_also_act_as_prepositions_never_override_kinship() -> None:
    body = "向阳的妻子陈红死了。\n于海的妹妹于静重伤。"
    facts = extract_canon_candidates(body, character_names=["向阳", "于海", "于静", "陈红"])
    assert {f.payload["character_name"] for f in facts} == {"陈红", "于静"}
    uncertain = extract_canon_candidates("于海的妹妹被捕。", character_names=["于海"])
    assert [(f.kind, f.summary) for f in uncertain] == [("timeline_event", "于海的妹妹被捕。")]


@pytest.mark.parametrize("body", [
    "公爵解除了艾琳的骑士身份，收回了她的封地。",
    "许闻舟把专利独家授权给了对手公司，对方答应分期付清六百万。",
    "艾琳与流亡王子卡斯帕结为同盟。",
    "曹操把缴获的书信当众烧掉，不再追究通敌之人。",
    "沈策的兄长沈筹被编入先登营，次日阵亡于官渡。",
    "裴照夜的副将石敢当断后时中了三箭，死在渡口。",
    "她用母亲留下的玉镯做抵押，向典当行借来四十万。",
    "谢无涯炼成了第一枚筑基丹，却被丹堂长老强行征走。",
    "沈砚拿到的令牌已经作废，城门不再对他开放。",
    "王明抵达了安州寻找弟弟，始终没找到人。",
    "林雪获得了带着诅咒的戒指，随即失去了意识。",
    "顾川失去了前往故乡的资格。",
])
def test_keep_the_whole_change_without_inventing_a_subject_or_object(body: str) -> None:
    for names in ((), ("沈砚", "艾琳", "沈策", "谢无涯", "许闻舟", "曹操", "王明", "林雪")):
        fact, = extract_canon_candidates(body, character_names=names)
        assert fact.summary == fact.evidence.excerpt == body
        assert fact.kind == "timeline_event"
        assert fact.payload["summary"] == body


def test_notice_and_gestures_are_not_changes_in_either_layer() -> None:
    body = "沈砚把那张停产通知折好，塞进了内袋。王川拿起了离职申请，低头看了看。"
    assert extract_canon_candidates(body, character_names=("沈砚", "王川")) == []


def test_long_summary_keeps_the_subject_and_consequence_without_joining_fragments() -> None:
    event = "林雪在晨雾里领着伤兵翻山，在黄昏前抵达了云州"
    body = "路旁有一排石碑，" * 80 + event + "，" + "夜风吹过树梢，" * 12 + "天黑了。"
    fact, = extract_canon_candidates(body, character_names=("林雪",))
    assert fact.kind == "timeline_event"
    assert fact.evidence.excerpt == body
    assert event in fact.summary and fact.summary in body and len(fact.summary) <= 80


def test_clean_payloads_use_only_a_local_noun_phrase() -> None:
    body = "白兰抵达了青石镇。白兰取得了令牌，又用它换了一辆车。沈砚获得三枚灵石。"
    facts = extract_canon_candidates(body, character_names=("白兰", "沈砚"))
    assert {(f.kind, f.subject_key) for f in facts} == {
        ("location_state", "白兰"), ("timeline_event", "白兰取得了令牌，又用它换了一辆车。"),
        ("resource_state", "沈砚:灵石"),
    }
    assert next(f.payload["location"] for f in facts if f.kind == "location_state") == "青石镇"
    assert next(f.payload["resource_name"] for f in facts if f.kind == "resource_state") == "灵石"


def test_title_followed_by_a_request_cannot_supply_a_name() -> None:
    body = "程砚秋的胃病加重了，医生要求她立刻住院。"
    for names in ((), ("程砚秋",), ("程砚秋", "医生", "秋")):
        fact, = extract_canon_candidates(body, character_names=names)
        assert fact.kind == "timeline_event"
        assert fact.summary == fact.payload["summary"] == fact.evidence.excerpt == body


_TITLED_CHAPTER = (
    "水手长哈克被捕。水手长哈克突破筑基境。水手长哈克抵达北港。水手长哈克发现了埋伏。"
    "水手长哈克记得前世的洪水。水手长哈克与船长罗兰结盟。水手长哈克得到灵石。"
)


def test_titles_do_not_enter_the_ledger_and_both_relationship_ends_must_be_registered() -> None:
    facts = extract_canon_candidates(_TITLED_CHAPTER, character_names=("哈克", "罗兰"))
    assert {(f.kind, f.subject_key) for f in facts} == {
        ("character_state", "哈克"), ("progression", "哈克"), ("location_state", "哈克"),
        ("character_knowledge", "哈克"), ("future_knowledge", "哈克"),
        ("relationship", "哈克→罗兰"), ("resource_state", "哈克:灵石"),
    }
    for names in ((), ("哈",), ("罗兰",), ("哈克",)):
        partial = extract_canon_candidates(_TITLED_CHAPTER, character_names=names)
        assert len(partial) == 7
        for fact in partial:
            assert fact.summary == fact.evidence.excerpt
            if "哈克" not in names or "罗兰" in fact.summary:
                assert fact.kind == "timeline_event"
                assert fact.payload["summary"] == fact.summary


@pytest.mark.parametrize("names", [
    (), ("旁人",), ("江澈", "顾长风", "沈砚", "陆沉", "艾琳", "哈克"),
    ("江月", "福伯", "赵敏", "宁缺", "莉娅", "陆行舟", "祖大寿", "苏寒", "沈建国",
     "赵峥", "林川", "陆沉", "师姐", "艾琳", "银盾骑士", "哈克", "罗兰"),
])
def test_person_fields_only_reference_the_roster_across_chapters(names: tuple[str, ...]) -> None:
    fixture = Path(__file__).parent / "fixtures" / "four_genre_quality.json"
    cases = json.loads(fixture.read_text(encoding="utf-8"))["cases"]
    chapters = [body for body, _ in CHAPTERS] + list(_REVIEW_CHAPTERS.values())
    chapters.extend(case[key] for case in cases for key in ("ai_body", "final_body", "explicit_body"))
    chapters.append(_TITLED_CHAPTER)
    for body in chapters:
        _assert_registered_fields(extract_canon_candidates(body, character_names=names), names)


def test_routine_gestures_sounds_and_small_purchases_do_not_hide_real_changes() -> None:
    routine = (
        "她把头发扎起来，又放下。锅里的水咕嘟咕嘟地响，窗玻璃蒙了一层白雾。"
        "他用手指在上面画了个圈。罗兰买了一包，边走边剥。"
        "我把辫子挽起来。水壶已经咔哒咔哒作响。罗兰顺手买了一袋瓜子。"
    )
    changes = (
        "罗兰买了一座矿山。\n罗兰买了一包灵石。\n她用手指在契约上签下自己的名字。\n"
        "水壶咔哒咔哒作响，罗兰被捕。\n罗兰花一万买了一包。"
    )
    for names in ((), ("罗兰",)):
        assert extract_canon_candidates(routine, character_names=names) == []
        facts = extract_canon_candidates(changes, character_names=names)
        assert {f.summary for f in facts if not f.uncertain} == set(changes.splitlines())
        detail = "她用手指在图上画了一道封印。"
        clue, = extract_canon_candidates(detail, character_names=names)
        assert clue.uncertain and clue.summary == detail
