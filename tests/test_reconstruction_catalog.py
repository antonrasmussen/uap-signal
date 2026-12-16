from reconstructions.build_catalog import _family, _identified, _object_sizes, _size_kind, _visual


def test_family_does_not_treat_metallic_or_elliptical_as_tic_tac():
    metallic = _visual("A shining metal, nearly round and slightly elliptical object.")
    metallic["colors"] = ["metallic"]
    metallic["shapes"] = ["elliptical"]
    assert _family(metallic) == "discs_and_spheres"

    tic_tac = {"shapes": ["tic-tac"], "bodies": [], "appendages": [], "colors": []}
    assert _family(tic_tac) == "elongated"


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
