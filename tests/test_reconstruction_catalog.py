from reconstructions.build_catalog import (
    _family,
    _identified,
    _object_sizes,
    _physics_paper,
    _size_kind,
    _visual,
)


def test_family_does_not_treat_metallic_or_elliptical_as_tic_tac():
    metallic = _visual("A shining metal, nearly round and slightly elliptical object.")
    metallic["colors"] = ["metallic"]
    metallic["shapes"] = ["elliptical"]
    assert _family(metallic) == "discs_and_spheres"

    tic_tac = {"shapes": ["tic-tac"], "bodies": [], "appendages": [], "colors": []}
    assert _family(tic_tac) == "elongated"
    assert _family({"shapes": ["cylindrical"], "bodies": [], "appendages": [], "colors": []}) == "elongated"
    assert _family({"shapes": ["diamond"], "bodies": [], "appendages": [], "colors": []}) == "structured"
    assert _family({"shapes": ["rectangular"], "bodies": [], "appendages": [], "colors": []}) == "structured"
    sphere = {
        "shapes": ["spherical", "cylindrical"],
        "bodies": [],
        "appendages": ["cylindrical pole"],
        "colors": [],
    }
    assert _family(sphere) == "discs_and_spheres"
    saucer = {
        "shapes": ["diamond-shaped", "saucer"],
        "bodies": [],
        "appendages": [],
        "colors": [],
    }
    assert _family(saucer) == "discs_and_spheres"


def test_observer_window_and_place_name_are_not_object_attributes():
    text = (
        "Observer looking out window did not know direction window faced. "
        "Observation from Silver Springs, Md. The object had a black edge and a greenish hue."
    )
    visual = _visual(text)
    assert "window" not in visual["appendages"]
    assert not any(color.lower() == "silver" for color in visual["colors"])
    assert "black" in visual["colors"]
    assert "greenish" in visual["colors"]
    assert "window" in _visual("The craft had a round window.")["appendages"]
    assert "silver" in [color.lower() for color in _visual("A silver disc.")["colors"]]
    assert not any(
        color.lower() == "silver"
        for color in _visual("An egg-shaped object near Silver Spring, Maryland.")["colors"]
    )
    assert "window" not in _visual("The craft had no marking, without window frames.")["appendages"]
    assert "window" in _visual("A lookout window was visible on the hull.")["appendages"]


def test_visual_keeps_standalone_red():
    assert "red" in _visual("Witnesses described black, silver, red, and blue.")["colors"]
    assert "red-orange" in _visual("The light was red-orange.")["colors"]


def test_sighting_propulsion_wording_is_not_a_physics_paper():
    assert _physics_paper(
        "Smoke Object AARO Memorandum for Record, 2026",
        "The object exhibited no discernible means of propulsion.",
        [],
    ) is False
    assert _physics_paper(
        "Mission Report, Syria, October 2024",
        "The UAP physical state was recorded as plasma, with propulsion means unknown.",
        [],
    ) is False


def test_negated_and_unrelated_attributes_are_not_scored():
    pie = _visual("The object was much brighter than ordinary aircraft, with no protrusions or vapor trails.")
    assert "protrusions" not in pie["appendages"]
    oil = _visual(
        "Investigators found a greenish oil spot about 24 inches in diameter at the alleged landing site."
    )
    assert not any(color.lower() == "greenish" for color in oil["colors"])
    assert oil["sizes"] == []
    assert "protrusions" in _visual("The disc had three protrusions.")["appendages"]
    assert "silver" in [color.lower() for color in _visual("No. 5 reported a silver disc.")["colors"]]
    nearby = _visual("A silver disc 30 feet long was seen near the landing site beside an oil spot.")
    assert "silver" in [color.lower() for color in nearby["colors"]]
    assert "30 feet long" in nearby["sizes"]


def test_subject_size_phrases_are_not_comparisons():
    assert _object_sizes("The size of the object comparable to that of a U.S. jet fighter.") == []
    assert _object_sizes("The size of the UAPs were approximately 1-2 meters.") == ["1-2 meters"]
    assert _object_sizes("The size of the cantilever decreases.") == []
    assert _object_sizes("The object was roughly the size of a large SUV.") == ["size of a large SUV"]


def test_observer_dwelling_window_is_not_an_appendage():
    text = "She saw a ball of fire through screen of window of dwelling."
    assert "window" not in _visual(text)["appendages"]
    assert "window" in _visual("The craft had a round window.")["appendages"]


def test_nearby_speed_or_altitude_does_not_drop_a_separate_size():
    assert "1-2 meters" in _object_sizes(
        "Traveling at speeds between 80-180 mph, with sizes approximately 1-2 meters."
    )
    assert "60 feet in circumference" in _object_sizes(
        "The object descended through clouds about 100 feet off the ground, was about 60 feet in circumference."
    )
    assert "400 yards" not in _object_sizes("The sheriff estimated the object to be 800 feet long and 400 yards away.")
    assert _object_sizes("A few cumulus clouds at 4,000 feet.") == []
    assert _object_sizes(
        "The object flew at an altitude of three to four feet above the pavement, moving 200-300 feet before disappearing."
    ) == []


def test_apparent_requires_a_recorded_size():
    assert _size_kind([], "A cycle of reappearance is becoming apparent.") is None
    assert _size_kind(["about the size of a basketball"], "about the size of a basketball") == "apparent"


def test_triangular_course_is_not_a_craft_shape():
    assert "triangular" not in _visual("The craft was flying a triangular course.")["shapes"]
    assert "triangular" in _visual("A triangular object crossed the sky.")["shapes"]


def test_dird_title_stays_a_physics_paper_when_a_shape_is_extracted():
    assert _physics_paper(
        "AAWSAP DIRD, Advanced Nuclear Propulsion for Manned Deep Space Missions, March 2010",
        "a slender cylindrical deuterium rod",
        ["cylindrical"],
    ) is True
    assert _physics_paper("SkyWatch Incident Report, California, 2024", "cylindrical object", ["cylindrical"]) is False


def test_object_sizes_drop_range_altitude_and_speed():
    text = (
        "The boat was approximately 800 yards off Martha's Vineyard. "
        "Visibility of 15 miles. The object was about 600 meters below the aircraft. "
        "A torpedo about 200 feet long and 6 feet wide moved at 600 to 800 miles per hour, "
        "and the sheriff estimated the object to be 800 feet long and 400 yards away."
    )
    sizes = _object_sizes(text)
    assert "200 feet long" in sizes
    assert "6 feet wide" in sizes
    assert "800 feet long" in sizes
    assert "800 yards" not in sizes
    assert "15 miles" not in sizes
    assert "600 meters" not in sizes
    assert "400 yards" not in sizes
    assert not any("miles" in size for size in sizes)


def test_comparison_size_stays_apparent_beside_a_distance():
    text = "A round object about the size of a Douglas DC-4 aircraft, approximately four miles away."
    sizes = _object_sizes(text)
    assert sizes == ["about the size of a Douglas DC-4 aircraft"]
    assert _size_kind(sizes, text) == "apparent"


def test_size_kind_ignores_unrelated_range_wording():
    text = "A disk estimated to be a solid object at about 3000 feet altitude, about 50 feet in diameter."
    sizes = _object_sizes(text)
    assert sizes == ["50 feet in diameter"]
    assert _size_kind(sizes, text) == "stated"


def test_identified_requires_an_affirmative_assessment():
    unresolved = (
        "The officer checked for aircraft and balloons, but concluded the sighting was unresolved."
    )
    assert _identified(unresolved) is False
    assert _identified("The preparing officer assessed the first patrol's object as likely a moonset.") is True
    assert _identified("LOOKS LIKE A BALLOON, SIMILAR TO PREVIOUSLY REPORTED UAP.") is True
    assert _identified("AARO assessed foreign intelligence activity as highly unlikely, while finding military aircraft dispensing flares partially plausible.") is False
    assert _identified("The preparing officer assessed the object as too fast to be a known type of aircraft.") is False
    assert _identified("The crew did not identify the light. The officer later assessed the first patrol's object as likely a moonset.") is True


def test_size_comparison_keeps_the_full_phrase():
    assert _object_sizes("The object was roughly the size of a large SUV.") == ["size of a large SUV"]
    assert _object_sizes("It was about the size of a basketball and a larger ball of light.") == [
        "about the size of a basketball"
    ]
    assert _object_sizes("A size of a beach ball behind a row of trees near the road.") == [
        "size of a beach ball"
    ]
    assert _object_sizes("It was the size of a dime held at arm's length.") == ["size of a dime"]
    assert _object_sizes("A pendulum the size of a basketball suspended 15-20 feet beneath it.") == [
        "size of a basketball",
        "15-20 feet",
    ]


def test_ranged_object_length_is_kept_and_msl_altitude_is_dropped():
    text = "The craft was 75 to 100 feet long and 400 yards away. The track was at 31,000 FT MSL."
    sizes = _object_sizes(text)
    assert "75 to 100 feet long" in sizes
    assert not any("31,000" in size or "31000" in size for size in sizes)
    assert _object_sizes("The aircraft had 200 feet of lateral separation at 17,000 MSL.") == []
    assert _object_sizes("It climbed at 45,000 feet per minute.") == []
