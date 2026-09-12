from app.canon_reconciliation.extractor import (
    extract_canon_candidates,
    extract_preference_candidates,
    text_sha256,
)


def test_extracts_evidence_with_python_code_point_offsets() -> None:
    body = "🌙𠀀剑鸣。沈砚得到三枚灵石，并突破炼气二层。"

    candidates = extract_canon_candidates(body)

    assert {item.kind for item in candidates} >= {
        "resource_state",
        "progression",
        "timeline_event",
    }
    for item in candidates:
        evidence = item.evidence
        assert body[evidence.start_char : evidence.end_char] == evidence.excerpt
        assert len(text_sha256(evidence.excerpt)) == 64


def test_four_genre_goldens_produce_relevant_typed_candidates() -> None:
    samples = {
        "eastern_fantasy": (
            "陆沉耗尽三枚灵石，终于突破筑基境界。",
            {"resource_state", "progression"},
        ),
        "western_fantasy": (
            "艾琳进入白塔，发现禁咒需要献出金币，随后与银盾骑士结盟。",
            {"location_state", "character_knowledge", "resource_state", "relationship"},
        ),
        "historical_rebirth": (
            "沈砚记得1998年的洪水会提前到来，这个秘密尚未告诉县令。",
            {"future_knowledge", "story_thread"},
        ),
        "urban_rebirth": (
            "林川得知旧厂订单被截走，决定带着父亲离开南平。",
            {"character_knowledge", "character_state", "location_state", "resource_state"},
        ),
    }

    for body, expected in samples.values():
        assert {item.kind for item in extract_canon_candidates(body)} >= expected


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

    candidates = extract_canon_candidates(body)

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
    assert any("主体待核对" in item.summary for item in candidates)
    assert all("主角" not in item.payload.values() for item in candidates)


def test_same_actor_uses_last_state_and_each_kind_is_bounded_with_notice() -> None:
    names = [f"角色{index}" for index in range(14)]
    body = "沈砚进入青云城。沈砚抵达白塔。" + "".join(
        f"{name}获得灵石。" for name in names
    )

    candidates = extract_canon_candidates(body, character_names=names)

    locations = [item for item in candidates if item.kind == "location_state"]
    assert len(locations) == 1
    assert locations[0].payload["location"] == "白塔"
    assert "最后一次" in locations[0].summary
    resources = [item for item in candidates if item.kind == "resource_state"]
    assert len(resources) == 12
    assert any("上限" in item.summary for item in resources)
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
    assert any("总计上限" in item.summary for item in candidates)
    long_candidates = extract_canon_candidates("沈砚记得前世，" + "旧事" * 700 + "。")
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
        for names in ((), ("沈砚", "林雪", "陆沉")):
            candidates = extract_canon_candidates(body, character_names=names)
            assert not any(item.kind == unsafe_kind for item in candidates)
            observer = next(item for item in candidates if item.kind == observer_kind)
            assert observer.subject_key == "沈砚"
            assert any("主体待核对" in item.summary for item in candidates)
            for item in candidates:
                evidence = item.evidence
                assert body[evidence.start_char:evidence.end_char] == evidence.excerpt


def test_different_clause_subjects_do_not_become_one_actor_location() -> None:
    body = "沈砚进入白塔，林雪离开青云城。"
    candidates = extract_canon_candidates(body, character_names=("沈砚", "林雪"))

    assert not any(item.kind == "location_state" for item in candidates)
    timeline = next(item for item in candidates if item.kind == "timeline_event")
    assert timeline.evidence.excerpt == body
    assert "主体待核对" in timeline.summary


def test_known_actor_inside_described_cognitive_complement_is_not_observer_state() -> None:
    candidates = extract_canon_candidates(
        "沈砚发现已经受伤的林雪。", character_names=("沈砚", "林雪"),
    )

    assert not any(item.kind == "character_state" for item in candidates)
    assert next(item for item in candidates if item.kind == "character_knowledge").subject_key == "沈砚"
