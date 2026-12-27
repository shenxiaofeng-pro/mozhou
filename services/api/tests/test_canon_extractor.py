from app.canon_reconciliation.extractor import (
    ExtractedCanonCandidate,
    extract_canon_candidates,
    extract_preference_candidates,
    text_sha256,
)


def _assert_registered_fields(
    candidates: list[ExtractedCanonCandidate], names: tuple[str, ...],
) -> None:
    person_fields = {"character_name", "holder_name", "subject_name", "source_name", "target_name"}
    for fact in candidates:
        if not names:
            assert fact.kind == "timeline_event", fact
        for key in person_fields.intersection(fact.payload):
            assert fact.payload[key] in names, fact
        if fact.payload.get("owner_name"):
            assert fact.payload["owner_name"] in names, fact


def test_extracts_evidence_with_python_code_point_offsets() -> None:
    body = "🌙𠀀剑鸣。沈砚得到三枚灵石，并突破炼气二层。"

    candidates = extract_canon_candidates(body, character_names=("沈砚",))

    assert [(item.kind, item.summary) for item in candidates] == [
        ("resource_state", "沈砚得到三枚灵石，并突破炼气二层。"),
    ]
    assert candidates[0].payload["resource_name"] == "灵石"
    assert candidates[0].evidence.start_char == 5
    for item in candidates:
        evidence = item.evidence
        assert body[evidence.start_char : evidence.end_char] == evidence.excerpt
        assert len(text_sha256(evidence.excerpt)) == 64


def test_four_genre_goldens_produce_relevant_typed_candidates() -> None:
    samples = {
        "eastern_fantasy": (
            "陆沉耗尽三枚灵石，终于突破筑基境界。",
            {"resource_state"},
        ),
        "western_fantasy": (
            "艾琳进入白塔，发现禁咒需要献出金币，随后与银盾骑士结盟。",
            {"location_state"},
        ),
        "historical_rebirth": (
            "沈砚记得1998年的洪水会提前到来，这个秘密尚未告诉县令。",
            {"future_knowledge"},
        ),
        "urban_rebirth": (
            "林川得知旧厂订单被截走，决定带着父亲离开南平。林川抵达泉州。",
            {"character_knowledge", "location_state"},
        ),
    }

    names = ("陆沉", "艾琳", "沈砚", "林川")
    for body, expected in samples.values():
        facts = extract_canon_candidates(body, character_names=names)
        _assert_registered_fields(facts, names)
        _assert_registered_fields(extract_canon_candidates(body), ())
        assert {item.kind for item in facts} == expected
        assert {item.summary for item in facts} == {s + "。" for s in body.split("。") if s}
        assert all(item.summary == item.evidence.excerpt for item in facts)


def test_preference_extraction_keeps_only_metrics_and_compact_rules() -> None:
    candidate = "他想了很久。\n" + "这件事情其实需要从很多年前慢慢说起。" * 8
    final = "他抬眼。\n“现在就做。”"

    preferences = extract_preference_candidates(candidate, final)

    assert preferences
    assert {item.dimension for item in preferences} >= {"pacing", "paragraphing"}
    for item in preferences:
        assert len(item.compact_rule) < 100
        assert candidate not in str(item.comparison_metrics)
        assert final not in str(item.comparison_metrics)


def test_identical_ai_candidate_does_not_invent_author_preference() -> None:
    body = "风从旧站台吹过。"

    assert extract_preference_candidates(body, body) == []


def test_chinese_actors_and_multiple_resources_and_locations() -> None:
    body = (
        "沈砚获得十枚灵石。林雪获得一百金币。沈砚与林雪结盟。"
        "沈砚离开青云城。林雪抵达白塔。"
    )

    candidates = extract_canon_candidates(body, character_names=("沈砚", "林雪"))

    resources = [item for item in candidates if item.kind == "resource_state"]
    assert [(item.payload["owner_name"], item.payload["resource_name"]) for item in resources] == [
        ("沈砚", "灵石"), ("林雪", "金币"),
    ]
    locations = [item for item in candidates if item.kind == "location_state"]
    assert [(item.payload["subject_name"], item.payload["location"]) for item in locations] == [
        ("沈砚", "青云城"), ("林雪", "白塔"),
    ]
    relation = next(item for item in candidates if item.kind == "relationship")
    assert (relation.payload["source_name"], relation.payload["target_name"]) == ("沈砚", "林雪")


def test_confirmed_actor_precedes_heuristics_and_unknown_actor_is_not_invented() -> None:
    candidates = extract_canon_candidates(
        "阿尔忒弥斯进入白塔。有人决定留下。众人受伤。",
        character_names=["阿尔忒弥斯"],
    )

    location = next(item for item in candidates if item.kind == "location_state")
    assert location.payload["subject_name"] == "阿尔忒弥斯"
    assert not any(item.kind == "character_state" for item in candidates)
    assert candidates == [location]
    assert all("主角" not in item.payload.values() for item in candidates)


def test_last_state_has_clean_summary_and_more_than_twelve_records_survive() -> None:
    names = [f"角色{index}" for index in range(14)]
    body = "沈砚进入青云城。沈砚抵达白塔。" + "".join(
        f"{name}获得灵石。" for name in names
    )

    candidates = extract_canon_candidates(body, character_names=[*names, "沈砚"])

    locations = [item for item in candidates if item.kind == "location_state"]
    assert len(locations) == 1
    assert locations[0].payload["location"] == "白塔"
    assert locations[0].summary == "沈砚抵达白塔。"
    resources = [item for item in candidates if item.kind == "resource_state"]
    assert len(resources) == 14
    assert all(item.summary == item.evidence.excerpt for item in resources)
    for item in candidates:
        evidence = item.evidence
        assert body[evidence.start_char:evidence.end_char] == evidence.excerpt


def test_extraction_limits_fit_reconciliation_and_payload_contracts() -> None:
    names = [f"角色{index}" for index in range(14)]
    body = "".join(
        f"{name}受伤，与林雪结盟，获得灵石，抵达白塔，发现未来秘密，记得前世突破。"
        for name in names
    ) + "".join(f"沈砚发现{word}。" for word in (
        "谜团", "追查", "尚未", "伏笔", "暗示", "真相",
    ))
    candidates = extract_canon_candidates(body, character_names=names)

    assert len(candidates) <= 100
    assert all("上限" not in item.summary for item in candidates)
    many = [f"旅客{i}" for i in range(110)]
    bounded = extract_canon_candidates("".join(f"{name}抵达南平。" for name in many)
                                       + "赵衡登基。", character_names=many)
    assert len(bounded) == 100
    assert bounded[0].summary == "赵衡登基。"
    long_candidates = extract_canon_candidates(
        "沈砚记得前世，" + "旧事" * 700 + "。", character_names=("沈砚",),
    )
    future = next(item for item in long_candidates if item.kind == "future_knowledge")
    assert len(str(future.payload["knowledge"])) <= 500


def test_embedded_actor_changes_are_not_assigned_to_the_observer() -> None:
    samples = (
        ("沈砚发现林雪受伤。", "character_state", "character_knowledge"),
        ("沈砚得知林雪获得十枚灵石。", "resource_state", "character_knowledge"),
        ("沈砚发现林雪与陆沉结盟。", "relationship", "character_knowledge"),
        ("沈砚记得林雪突破筑基境界。", "progression", "future_knowledge"),
    )
    for body, unsafe_kind, observer_kind in samples:
        for names in ((), ("林雪", "陆沉"), ("沈砚",), ("沈砚", "林雪", "陆沉")):
            candidates = extract_canon_candidates(body, character_names=names)
            assert not any(item.kind == unsafe_kind for item in candidates)
            if "沈砚" in names:
                observer = next(item for item in candidates if item.kind == observer_kind)
                assert observer.subject_key == "沈砚"
                assert candidates == [observer]
            else:
                assert [(item.kind, item.summary) for item in candidates] == [("timeline_event", body)]
            for item in candidates:
                evidence = item.evidence
                assert body[evidence.start_char:evidence.end_char] == evidence.excerpt


def test_different_clause_subjects_do_not_become_one_actor_location() -> None:
    body = "沈砚进入白塔，林雪离开青云城。"
    candidates = extract_canon_candidates(body, character_names=("沈砚", "林雪"))

    assert [(f.kind, f.subject_key, f.payload["location"], f.summary) for f in candidates] == [
        ("location_state", "沈砚", "白塔", "沈砚进入白塔"),
        ("location_state", "林雪", "青云城", "林雪离开青云城。"),
    ]


def test_known_actor_inside_described_cognitive_complement_is_not_observer_state() -> None:
    candidates = extract_canon_candidates(
        "沈砚发现已经受伤的林雪。", character_names=("沈砚", "林雪"),
    )

    assert not any(item.kind == "character_state" for item in candidates)
    assert next(item for item in candidates if item.kind == "character_knowledge").subject_key == "沈砚"


def test_quoted_sentences_stay_whole_and_reset_at_paragraphs() -> None:
    from app.canon_reconciliation.extractor import sentence_spans

    sentences = [
        '🌙𠀀沈砚说，“接。别挂！听见了吗？”',
        '「他说，『出发！』你去吗？」',
        '"接。等一等！"',
        '“这句话没说完。别走！',
        '三天后，船队启航。',
    ]
    body = "  " + "\r\n　".join(sentences)
    spans = sentence_spans(body)
    assert [span.excerpt for span in spans] == sentences
    for span in spans:
        assert body.index(span.excerpt) == span.start_char
        assert body[span.start_char:span.end_char] == span.excerpt


def test_dialogue_rich_chapter_goldens() -> None:
    # Original micro-chapters. Every expected excerpt is also the exact evidence.
    samples = [
        ("都市重生·电话", ('🌙𠀀电话在响。沈砚说，“接。别挂！厂子破产了？”\n'
         '“你听谁说的？”沈砚没有立刻回答。街上灯火通明。\n'
         '沈砚重生回到1998年。三天后，南平纺织厂正式破产。'),
         {"沈砚重生回到1998年。": "future_knowledge",
          "三天后，南平纺织厂正式破产。": "timeline_event"}),
        ("都市重生·合约", ('「再赌一次？」「不！」林川心想，万一签约失败呢？\n'
         '1999年3月8日，远航公司成立。林川获得两成股份。\n'
         '他说，「这次不会失去你。」'),
         {"1999年3月8日，远航公司成立。": "timeline_event", "林川获得两成股份。": "resource_state"}),
        ("历史重生·漕运", ('“陛下，『三天后起兵！』是伪诏。”\n“朕知道。”\n'
         '赵衡记得前世的漕船沉在渡口。次日，水师启航。江面雾气沉沉。'),
         {"赵衡记得前世的漕船沉在渡口。": "future_knowledge", "次日，水师启航。": "timeline_event"}),
        ("历史重生·边关", ('“将军说，守住！别撤！”\n“若是城破呢？”\n'
         '三月初七，北军攻陷雁门关。裴昭与赵衡结盟。塞外落雪无声。'),
         {"三月初七，北军攻陷雁门关。": "timeline_event", "裴昭与赵衡结盟。": "relationship"}),
        ("东方玄幻·破境", ('“师兄突破了吗？”\n「还早。莫急！」\n'
         '山巅的云海翻涌。晨光突破云层。陆沉耗尽最后三枚灵石。陆沉突破筑基境。'),
         {"陆沉耗尽最后三枚灵石。": "resource_state", "陆沉突破筑基境。": "progression"}),
        ("西方奇幻·王座", ('"骑士团已结盟！"\n"谁说的？"\n'
         '魔法灯照亮了长廊。艾琳担心国王死亡。三天后，艾琳加冕为王。艾琳与银盾骑士结盟。'),
         {"三天后，艾琳加冕为王。": "timeline_event", "艾琳与银盾骑士结盟。": "relationship"}),
        ("西方奇幻·残页", ('“他们签约了。白塔已经沦陷！\n'
         '七天后，远征队出发。薇拉抵达冰原。雪原上空一片灰暗。'),
         {"七天后，远征队出发。": "timeline_event", "薇拉抵达冰原。": "location_state"}),
    ]
    names = ("沈砚", "林川", "赵衡", "裴昭", "陆沉", "艾琳", "银盾骑士", "薇拉")
    for title, body, expected in samples:
        candidates = extract_canon_candidates(body, character_names=names)
        _assert_registered_fields(candidates, names)
        _assert_registered_fields(extract_canon_candidates(body), ())
        assert len(candidates) == len(expected), title
        assert {c.evidence.excerpt: c.kind for c in candidates} == expected, title
        for item in candidates:
            evidence = item.evidence
            assert body[evidence.start_char:evidence.end_char] == evidence.excerpt
            assert evidence.start_char == body.index(evidence.excerpt)
            assert item.summary == evidence.excerpt


def test_important_events_precede_minor_movements_without_duplicate_timeline() -> None:
    names = [f"旅客{i}" for i in range(16)]
    candidates = extract_canon_candidates(
        "".join(f"{name}抵达南平。" for name in names)
        + '“三天后，港口就会封锁！”\n三天后，商队出发。沈砚死亡。'
        + '沈砚没有签约。薄雾进入山谷。昨天的雨还在下。', character_names=names,
    )
    assert {c.summary for c in candidates[:2]} == {"三天后，商队出发。", "沈砚死亡。"}
    assert len(candidates) == 18
    assert len({c.evidence.start_char for c in candidates}) == 18


def test_decisions_and_observations_do_not_duplicate_the_implied_event() -> None:
    body = "林川决定带父亲离开南平。沈砚发现宗门藏着一个秘密。陆沉终于突破筑基境。"
    facts = extract_canon_candidates(body, character_names=("林川", "沈砚", "陆沉"))
    assert [(item.kind, item.subject_key) for item in facts] == [
        ("progression", "陆沉"), ("character_state", "林川"), ("character_knowledge", "沈砚"),
    ]
    assert facts[0].payload["rank"] == "筑基境"
    assert len({item.summary for item in facts}) == len(facts)


def test_unsupported_or_hypothetical_events_are_not_committed_as_facts() -> None:
    body = (
        "沈砚记得老街的灯光。林川进入了沉思。沈砚未签约。假如远航公司破产，父亲怎么办？"
        "夜风进入房间。死亡的气息在林间弥漫。这个假设成立。"
        "她心中盼望三天后就能出发。陆沉想突破金丹境。"
    )
    assert extract_canon_candidates(body) == []


def test_long_event_keeps_exact_evidence_and_abbreviates_only_the_summary() -> None:
    body = "三天后，商队出发，" + "驼铃响个不停，" * 24 + "直到山口。"
    event, = extract_canon_candidates(body)
    assert event.kind == "timeline_event"
    assert len(event.summary) <= 80
    assert event.summary.startswith("三天后，商队出发")
    assert event.evidence.excerpt == event.payload["summary"] == body


# Free-form chapters from review. Check the claims, not the presence of keywords in evidence.
_REVIEW_CHAPTERS = {
    "都市": """灯一盏一盏亮起来，机器的轰鸣压过了雨声，沈砚第一次觉得这座厂还活着。
“你真要接这单？”林雪压低声音，“账上只剩四千二。”
沈砚没有立刻回答。他把钢笔拧开，在合同末页签下自己的名字，又把三成预付款的数字圈了两遍。
晚上九点，外贸公司的预付款到账，三万六千元，一分不少。
“从今天起，二号车间归你管。”沈砚把钥匙放进老周手里。老周愣了半天，才把钥匙攥紧。
第二天一早，副厂长陈国栋带着三名会计堵在厂门口，当众宣布冻结厂里的账户。
林雪从账本夹层里翻出一张发票，上面的公章是假的。她终于明白，前世那笔亏空根本不是父亲签的字。
沈建国咳出一口血，被工友们抬上了救护车。
沈砚答应母亲，月底之前一定把老宅赎回来。""",
    "历史": """崇祯二年十月，后金大军绕道蒙古，破大安口。
陆行舟勒住马，望着北面的烟尘，一言不发。
“大人，遵化丢了。”斥候滚下马来，满脸是血。
三日后，袁崇焕率关宁铁骑九千入援京师，驻广渠门外。陆行舟奉命押送火药，从通州走水路进了城。
他用六门佛郎机换来了孙承宗的一纸手令，自此可以调动通州仓的存粮。
孙承宗看完地图，问他：“你怎么知道皇太极会走这条路？”陆行舟垂下眼，没有解释。
当夜，陆行舟与祖大寿歃血为盟，约定互不相负。
十一月二十日，广渠门血战，陆行舟左臂中箭。""",
    "东方玄幻": """山风卷着松涛，青云峰上的灯火次第亮起。
苏寒盘坐在寒潭边，丹田里的气旋骤然一缩，随即炸开。炼气九层的壁障碎了，他睁开眼，筑基已成。
“师弟，你……”柳轻眉退了半步，“你昨天才炼气七层。”
苏寒把那枚残缺的玉简收入袖中，没有告诉任何人玉简会说话。
执法长老赵无极废去林岳的修为，将他逐出山门。
三日后的宗门大比，苏寒以一剑斩断对手的本命飞剑，拿下外门第一，得赐一枚凝元丹。
玉简忽然开口：“小子，你师父当年不是走火入魔，是被人下了毒。”
苏寒攥紧了拳。他拜入丹峰门下，成了丹峰三百年来第一个剑修。""",
    "西方奇幻": """雾从北境的冰湖上漫过来，盖住了灰塔的尖顶。
艾琳把断剑插回鞘里，跪在老国王的榻前。
“去找灰塔的守门人。”老国王说完最后一个字，手垂了下去。
钟声响了七下。第二天正午，罗兰公爵在大教堂戴上了王冠。
艾琳带着二十名骑兵连夜离开王都，把王室印玺缝进了斗篷。
在边境的旅店里，她遇到了半精灵法师凯尔。凯尔欠她父亲一条命，答应替她打开灰塔的门。
追兵在黎明时赶到，骑士长布莱恩为掩护众人断后，死在了石桥上。
艾琳的右眼从那天起再也看不见东西。""",
    "无变化": """“走不走？”“再等等。”“等什么？”
雨还在下。屋檐的水滴成一条线，灯影晃了晃。
“你说，人死了以后会去哪儿？”她问。他没有接话，只把火拨旺了些。
远处传来几声狗叫，夜更深了。""",
}


def test_review_chapters_capture_consequences_without_gestures_or_quoted_claims() -> None:
    expected = {
        "都市": [
            ("他把钢笔拧开", "合同", "签下", "圈了两遍"), ("预付款", "到账", "三万六千元"),
            ("陈国栋", "冻结", "账户"), ("发票", "公章", "假"),
            ("她终于明白", "亏空", "不是父亲签的字"), ("沈建国", "咳", "血", "救护车"),
            ("沈砚", "答应", "月底", "老宅", "赎回"),
        ],
        "历史": [
            ("后金", "破大安口"), ("袁崇焕", "入援京师", "驻广渠门"),
            ("陆行舟", "进了城"), ("换来", "手令"), ("可以调动", "通州仓", "存粮"),
            ("陆行舟", "祖大寿", "歃血为盟"), ("陆行舟", "左臂中箭"),
        ],
        "东方玄幻": [
            ("炼气九层的壁障碎了", "筑基已成"), ("苏寒", "玉简", "收入"),
            ("林岳", "修为", "废"), ("林岳", "逐出山门"),
            ("苏寒", "外门第一"), ("苏寒", "得赐", "凝元丹"), ("他拜入丹峰", "第一个剑修"),
        ],
        "西方奇幻": [
            ("罗兰", "戴上", "王冠"), ("艾琳", "离开王都"), ("艾琳", "印玺", "缝进"),
            ("凯尔", "答应", "打开灰塔的门"), ("布莱恩", "死在", "石桥"),
            ("艾琳", "右眼", "看不见"),
        ],
        "无变化": [],
    }
    fragments = (
        "轰鸣", "压低声音", "只剩四千二", "回答", "归你管", "攥紧",
        "勒住马", "烟尘", "遵化丢了", "垂下眼", "皇太极", "松涛", "退了半步",
        "昨天才", "下了毒", "走火入魔", "雾从", "插回鞘里", "去找灰塔", "钟声",
    )
    for title, body in _REVIEW_CHAPTERS.items():
        facts = extract_canon_candidates(body)
        summaries = [item.summary for item in facts]
        if not expected[title]:
            assert facts == []
        for words in expected[title]:
            assert any(all(word in s for word in words) for s in summaries), (title, words, summaries)
        assert len(set(summaries)) == len(facts)
        for item in facts:
            assert item.summary == item.evidence.excerpt
            if "钢笔" in item.summary or "圈了两遍" in item.summary:
                assert "在合同末页签下自己的名字" in item.summary
            assert not any(word in item.summary for word in fragments), (title, item.summary)
            evidence = item.evidence
            assert body[evidence.start_char:evidence.end_char] == evidence.excerpt
            assert body.index(evidence.excerpt) == evidence.start_char


def test_subjects_are_local_to_one_unambiguous_paragraph() -> None:
    body = (
        "🌙𠀀。何静走上台。她当着全体职工的面辞去了财务总监一职。\r\n"
        "她把股权转给了新合伙人。\n"
        "赵牧叫住韩峰。他在清晨被捕。\n"
        "程澈和章远都在场。他带着密信离开了安州。\n"
        "祭司塞缪尔没有答话。他被人打断了两条腿。"
    )
    facts = extract_canon_candidates(body)
    assert all(f.kind == "timeline_event" for f in facts)
    assert {f.summary for f in facts} == {
        "她当着全体职工的面辞去了财务总监一职。", "她把股权转给了新合伙人。",
        "他在清晨被捕。", "他带着密信离开了安州。", "他被人打断了两条腿。",
    }
    for f in facts:
        assert body[f.evidence.start_char:f.evidence.end_char] == f.evidence.excerpt


def test_important_changes_survive_without_inventing_owners_or_dropping_costs() -> None:
    body = (
        "仓里只剩二十石稻谷。\n"
        "黎明之前，他以自己的爵位为代价，换得了全家人的自由。\n"
        "顾南舟站起身。他把房子卖给了老赵。\n"
        "团长阿尔忒弥斯当场宣布辞职。\n"
        "庄宁把地图交给了老魏。\n"
        "齐安借着夜色潜入王宫。"
    )
    facts = extract_canon_candidates(body, character_names=("阿尔忒弥斯", "齐安"))
    assert len(facts) == 6
    assert facts[0].subject_key == "阿尔忒弥斯"
    assert any(f.summary == "他把房子卖给了老赵。" and f.kind == "timeline_event" for f in facts)
    assert any("爵位" in f.summary and "自由" in f.summary for f in facts)
    assert any(f.kind == "location_state" and f.subject_key == "齐安" for f in facts)
    assert not any(f.kind == "resource_state" for f in facts)
    assert facts[-1].kind == "timeline_event"


def test_health_role_and_victory_are_independent_of_each_other() -> None:
    body = "前锋周武在守城战中身负重伤。周武以三百残兵击退敌军。周武随后被任命为都督。"
    facts = extract_canon_candidates(body, character_names=("周武",))
    assert len(facts) == 3
    assert any("身负重伤" in f.summary for f in facts)
    assert any("击退敌军" in f.summary for f in facts)
    assert any("被任命为都督" in f.summary for f in facts)
    assert sum(f.kind == "character_state" and f.subject_key == "周武" for f in facts) == 1


def test_false_changes_and_dialogue_do_not_unlock_fallbacks() -> None:
    body = (
        "「天亮以后我们就出发。」老人没有再说什么。\n"
        "梁月低下头，假如她卖掉宅子，孩子们就会离开。\n"
        "暮色中，光线一点点失去了温度。她发现窗外的雨还没有停。\n"
        "那阵风穿过了城门，巷子里只剩下一片寂静。\n"
        "叶青心里想着，明天就辞去差事。他担心会失去一切。\n"
        "小孩盯着天空，盼着父亲回到村里。那一刻，他终于明白了。\n"
        "杨平原以为钱已经到账，然而银行没有任何记录。"
    )
    assert extract_canon_candidates(body) == []


def test_ordinary_motion_and_speculation_stay_out_even_with_a_named_subject() -> None:
    body = (
        "周瑜快步来到了窗前，望着灯火。她随即转身离开了房间。"
        "她接过茶盏，摇了摇头，又把茶盏放回桌上。"
        "她的心里闪过一个念头，也许这场仗已经输了。"
        "也许周瑜早就签了字。她心想，次日一早就辞去官职。"
        "周瑜拿起纸，盯着那份尚未签署的转让协议。"
        "桌上只剩下空杯子，周瑜回到了座位上。"
    )
    assert extract_canon_candidates(body, character_names=("周瑜",)) == []


def test_new_clause_subject_and_decision_complement_are_not_reassigned() -> None:
    body = (
        "主帅许定被朝廷革职，兵符暂交给副将赵怀。\n"
        "长老们一致决定，把他逐出师门。\n"
        "贺明坐在桌边，厂里的账户已经被冻结。\n"
        "季川领着商队走了三天，在黄昏时抵达宁州。"
    )
    facts = extract_canon_candidates(body, character_names=("许定", "季川"))
    assert {f.summary for f in facts} == set(body.splitlines())
    by_name = {f.subject_key: f.kind for f in facts}
    assert by_name["许定"] == "character_state"
    assert "季川" not in by_name
    assert by_name["季川领着商队走了三天，在黄昏时抵达宁州。"] == "timeline_event"
    assert not any(f.kind == "resource_state" for f in facts)


def test_standalone_titles_remain_valid_participants_in_relationships() -> None:
    body = "陆沉进入云泽宗门，与师姐结盟。\n陆沉与师姐结盟。\n团长加文与老国王决裂。"
    facts = extract_canon_candidates(body, character_names=("陆沉", "师姐", "加文", "老国王"))
    assert [f.summary for f in facts if f.kind == "location_state"] == ["陆沉进入云泽宗门，与师姐结盟。"]
    assert {(f.payload["source_name"], f.payload["target_name"])
            for f in facts if f.kind == "relationship"} == {("陆沉", "师姐"), ("加文", "老国王")}
    partial = extract_canon_candidates(body, character_names=("陆沉", "加文"))
    assert {f.summary for f in partial if f.kind == "timeline_event"} == set(body.splitlines()[1:])
