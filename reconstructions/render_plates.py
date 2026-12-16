"""Generate hypothetical reconstruction plates and write a sidecar for each."""

from __future__ import annotations

import base64
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parent
PLATES = ROOT / "plates"
STAGING = ROOT / ".plate-staging"
STYLE = (
    "One three-quarter view, centered, plain light gray background, "
    "neutral reconstruction plate, soft even light. No text, no labels, no captions, "
    "no watermark, no multi-view sheet, no blueprint. Do not add rivets, seams, windows, "
    "insignia, antennas, or propulsion hardware unless the description names them. "
    "Include every object and any scale figure named in the plate description."
)

PLATE_SPECS = [
    {
        "id": "d190-cylinder",
        "family": "structured",
        "title": "Martha's Vineyard cylinder, 1957",
        "documents": ["DOW-UAP-D190"],
        "quote": "Cylindrical. Nickel. Aluminum. Trihedral protrusions on front, rear and sides (exact number unknown).",
        "assessment": "No further investigation was conducted; the reporting office assumed action had already been taken.",
        "inferred": "Exact protrusion count and cylinder length were not stated. The recovered source page names the surface as nickel and aluminum.",
        "prompt": "A single cylindrical craft colored nickel and aluminum, with a few plain triangular protrusions on the front, rear, and sides. No end openings, no rivets, no windows.",
    },
    {
        "id": "d191-oval",
        "family": "elongated",
        "title": "Levelland white-green oval, 1957",
        "documents": ["DOW-UAP-D191"],
        "quote": "He then saw a white object with a greenish tint, oval shaped and estimated 75 to 100 feet long.",
        "assessment": "The preparing officer found Newel Wright's account the most credible and left the sighting unresolved.",
        "inferred": "Length is a witness estimate. No surface detail beyond white with a greenish tint.",
        "prompt": "A white oval craft with a greenish tint, resting just above flat ground. A small standing adult figure nearby only as a scale reference for an object about 75 to 100 feet long. No windows.",
    },
    {
        "id": "d191-torpedo",
        "family": "elongated",
        "title": "Levelland blue torpedo, 1957",
        "documents": ["DOW-UAP-D191"],
        "quote": "Pedro Saucedo described seeing a torpedo-shaped blue object with yellow flame and white smoke, about 200 feet long and 6 feet wide.",
        "assessment": "The preparing officer treated this as part of the Levelland reports and did not identify the object.",
        "inferred": "Length and width are witness estimates.",
        "prompt": "A blue torpedo-shaped craft, very long and narrow, with a yellow flame and white smoke at the rear. A small standing adult figure nearby only as a scale reference. No wings, no windows.",
    },
    {
        "id": "d204-carrot",
        "family": "elongated",
        "title": "Virginia vertical carrot, 1957",
        "documents": ["DOW-UAP-D204"],
        "quote": "Charles N. Booth observed a carrot-shaped, bright red-orange object approximately 12-14 feet long and 2 feet wide, maintaining a vertical position with the narrow end up.",
        "assessment": "No identification was made. Other witnesses described an elongated egg with a trailing blast area and an elongated diamond-shaped light.",
        "inferred": "Drawn as Booth described it. The other two witness shapes are not merged into this object.",
        "prompt": "A bright red-orange carrot-shaped object, vertical, narrow end up, about six times longer than it is wide. No projections. A small standing adult figure nearby only as a scale reference.",
    },
    {
        "id": "d197-bell",
        "family": "elongated",
        "title": "Michigan silver-gray bell, 1957",
        "documents": ["DOW-UAP-D197"],
        "quote": "The object was described as bell-shaped, silver gray, about the size of a basketball, with four lights possibly port holes (two only half visible), and a heavy line dividing top and bottom.",
        "assessment": "No follow-up conclusion is in the supplied claims. The basketball size is apparent, not a measured hull.",
        "inferred": "Portholes are labeled possible. No scale figure, because the size is apparent.",
        "prompt": "A silver-gray bell-shaped craft with a heavy horizontal line dividing top and bottom, and four small lights, two of them only half visible. No scale figure. No extra windows.",
    },
    {
        "id": "d194-pearl-egg",
        "family": "discs_and_spheres",
        "title": "New Mexico mother-of-pearl egg, 1957",
        "documents": ["DOW-UAP-D194"],
        "quote": "James W. Stokes reported seeing an egg-shaped object with a mother-of-pearl color and faint purplish tinge.",
        "assessment": "The preparing officer assessed the sighting as possibly an optical phenomenon or mirage.",
        "inferred": "No physical size was stated.",
        "prompt": "An egg-shaped craft, lustrous mother-of-pearl with a faint purplish tinge. No windows, no scale figure.",
    },
    {
        "id": "d193-bright-egg",
        "family": "discs_and_spheres",
        "title": "White Sands bright egg, 1957",
        "documents": ["DOW-UAP-D193"],
        "quote": "A very bright, egg-shaped object descending to about fifty yards altitude; estimated 75 to 100 yards in diameter and about 2-3 miles away.",
        "assessment": "The preparing officer assessed the first patrol's object as likely a moonset.",
        "inferred": "The yard estimate is at long range. The plate does not pretend to a measured hull, and no scale figure is shown.",
        "prompt": "A very bright egg-shaped object, luminous, with no surface detail. No scale figure, no windows.",
    },
    {
        "id": "d213-pie-tin",
        "family": "structured",
        "title": "La Jolla chromium pie tin, 1949",
        "documents": ["DOW-UAP-D213"],
        "quote": "Mrs. Selby described a large, bright, round object resembling a chromium plated pie tin, about the size of a Douglas DC-4, with no protrusions.",
        "assessment": "The file records the interview and does not identify the object in the claims used here.",
        "inferred": "DC-4 size is a comparison at about four miles, not a measured diameter. No scale figure.",
        "prompt": "A large bright round object shaped like a chromium-plated pie tin, flat and circular, with no protrusions, no trail. No scale figure.",
    },
    {
        "id": "d213-ovals",
        "family": "discs_and_spheres",
        "title": "Glendale metallic ovals, 1949",
        "documents": ["DOW-UAP-D213"],
        "quote": "Charles E. Whitton reported two bright metallic oval objects that reflected sunlight, with no visible projections.",
        "assessment": "The file records the interview and sketches; no identification is in the claims used here.",
        "inferred": "No size was stated.",
        "prompt": "Two bright metallic oval objects reflecting sunlight, side by side, with no projections, no trail. No scale figure.",
    },
    {
        "id": "d164-rings",
        "family": "structured",
        "title": "Indiana cloudy rings, 1953",
        "documents": ["DOW-UAP-D164"],
        "quote": "Two large white cloudy circular ring-shaped objects, each with four bright equidistant points of light rotating slowly clockwise, and a bluish-white vapor trail.",
        "assessment": "No physical evidence was found. The report does not identify the objects.",
        "inferred": "No physical size was stated. The mile figures in the claims are distances, not object size.",
        "prompt": "Two white cloudy circular rings of smoke or vapor, each with four bright points of light spaced evenly, and a bluish-white vapor trail. No solid hull, no scale figure.",
    },
    {
        "id": "d163-ellipse",
        "family": "discs_and_spheres",
        "title": "Sweden metallic ellipse, 1953",
        "documents": ["DOW-UAP-D163"],
        "quote": "A shining metal, nearly round and slightly elliptical object, producing no visible exhaust or condensation trail.",
        "assessment": "A Swedish Air Board source described the witness as untrustworthy. No identification is recorded in the claims.",
        "inferred": "600 meters is the reported distance below the aircraft, not the object's size.",
        "prompt": "A shining metal object, nearly round and slightly elliptical, with no exhaust and no trail. No scale figure, no windows.",
    },
    {
        "id": "d105-discs",
        "family": "discs_and_spheres",
        "title": "Great Falls aluminum discs, 1950",
        "documents": ["DOW-UAP-D105"],
        "quote": "Two bright disc-shaped objects of bright clean aluminum, about fifty feet in diameter and three feet in depth, with no exhaust and no wings.",
        "assessment": "The file records the Mariana film. The claims used here do not give a later identification.",
        "inferred": "Diameter and depth are the observer's estimates.",
        "prompt": "Two bright disc-shaped craft with a clean aluminum surface, thin, about sixteen times wider than they are thick. No wings, no exhaust, no lights. A small standing adult figure nearby only as a scale reference.",
    },
    {
        "id": "d027-sphere-bar",
        "family": "discs_and_spheres",
        "title": "Glowing sphere with lower bar, 2023",
        "documents": ["DOW-UAP-D027"],
        "quote": "A glowing hot spherical object with a vertical unwavering cylindrical pole or bar attached on the bottom, possibly reflecting in the water.",
        "assessment": "The observer assessed the UAP as benign. No material was recovered.",
        "inferred": "The bar is shown, and the caption states it may have been a reflection rather than a solid structure.",
        "prompt": "A glowing hot sphere over dark water, with a vertical cylindrical bar beneath it that looks possibly like a reflection. No windows, no scale figure.",
    },
    {
        "id": "d176-triangle",
        "family": "triangles",
        "title": "Matte black featureless triangle, 2026",
        "documents": ["DOW-UAP-D176", "FBI-UAP-D043"],
        "quote": "A matte black triangular craft with no visible propulsion or structural features, ascending vertically and then hovering.",
        "assessment": "A ground survey the next morning found no wreckage. The reports do not identify the craft.",
        "inferred": "Drawn as a featureless triangle. The FBI account estimates a much smaller wingspan than the AARO 200 to 300 foot altitude figure; altitude is not hull size.",
        "prompt": "A matte black triangular craft, extremely thin, with a continuous featureless surface. No lights, no cockpit, no intakes, no panel lines. No scale figure.",
    },
    {
        "id": "pr046-sensor",
        "family": "structured",
        "title": "Indo-Pacific sensor shape, 2024",
        "documents": ["DOW-UAP-PR046"],
        "quote": "A football-shaped body with three radial projections: one oriented vertically, and two oriented downward at 45 degrees.",
        "assessment": "The catalog text says this is a video description, not an identification.",
        "inferred": "Catalog-only. The origin file was not a PDF. Drawn from the catalog sentence.",
        "prompt": "A football-shaped body with three radial projections: one straight up, and two angled downward at 45 degrees. Infrared-like pale contrast on a plain gray field. No scale figure.",
    },
    {
        "id": "fbi-2023-ellipsoid",
        "family": "elongated",
        "title": "Bronze metallic ellipsoid, September 2023",
        "documents": ["FBI September 2023 Sighting - Composite Sketch"],
        "quote": "An apparent ellipsoid bronze metallic object materializing out of a bright light, 130-195 feet in length.",
        "assessment": "Catalog description only. The sketch itself was not available, so the plate is drawn from that sentence.",
        "inferred": "Length is the catalog range. The sketch itself was not retrieved.",
        "prompt": "A bronze metallic ellipsoid emerging from a bright light, elongated. A small standing adult figure nearby only as a scale reference. No windows.",
    },
    {
        "id": "d216-orange-disk",
        "family": "discs_and_spheres",
        "title": "Washington orange disk, 1952",
        "documents": ["DOW-UAP-D216"],
        "quote": "Washington National Airport controllers visually observed an orange disk at about 3,000 feet altitude.",
        "assessment": "The file records the visual report. The 3,000 feet is altitude, not diameter.",
        "inferred": "No physical size was stated.",
        "prompt": "An orange disk in a dark sky. No windows, no scale figure, no trail.",
    },
    {
        "id": "atic-daylight",
        "family": "discs_and_spheres",
        "title": "ATIC daylight metallic sphere or ellipse",
        "documents": ["CIA-UAP-D027"],
        "quote": "ATIC classifies daylight reports as spherical or elliptical objects with bright metallic luster of varying sizes.",
        "assessment": "This is a 1952 taxonomy composite, not a single sighting.",
        "inferred": "Composite plate. No single size.",
        "prompt": "A spherical to slightly elliptical object with a bright metallic luster, daylight. No windows, no scale figure. Composite taxonomy plate, not a specific incident.",
    },
    {
        "id": "atic-night",
        "family": "discs_and_spheres",
        "title": "ATIC night fireball",
        "documents": ["CIA-UAP-D027"],
        "quote": "Night reports of lights and various luminosities such as green, flaming-red or blue-white fireballs.",
        "assessment": "This is a 1952 taxonomy composite, not a single sighting.",
        "inferred": "Composite plate of the night category. Shown as a luminous fireball with no hull.",
        "prompt": "A night fireball, blue-white with a hint of green and red luminosity, no solid hull. No scale figure. Composite taxonomy plate.",
    },
    {
        "id": "d174-biped",
        "family": "creatures",
        "title": "Utah bipedal dog- or wolf-like figure",
        "documents": ["DOW-UAP-D174"],
        "quote": "A large dog- or wolf-like bipedal creature, six to seven feet tall when standing on two legs.",
        "assessment": "Witness summaries in a BAASS field report, not a measured specimen. DNA results are not in the claims used here.",
        "inferred": "Face, eyes, and skin are not described. Any such detail is model fill.",
        "prompt": "A dog-like or wolf-like creature standing upright on two legs, about six to seven feet tall. Fur suggested only as a canine body plan. Face not detailed. A scale mark is unnecessary if the figure fills the frame as a standing animal. Plain background.",
    },
    {
        "id": "d174-troll",
        "family": "creatures",
        "title": "Utah hairy troll-like figure",
        "documents": ["DOW-UAP-D174"],
        "quote": "Small, hairy, three-foot tall troll-like creatures with long arms, running somewhat like chimpanzees.",
        "assessment": "Witness summaries in a BAASS field report, not a measured specimen.",
        "inferred": "Hairy bodies and long arms are on the recovered source page. Face is not described; any facial detail is model fill.",
        "prompt": "A small hairy bipedal creature about three feet tall, with very long arms hanging low, in a knuckle-walking posture. Face not detailed. Plain background.",
    },
    {
        "id": "d174-worm",
        "family": "creatures",
        "title": "Utah worm-like creature",
        "documents": ["DOW-UAP-D174"],
        "quote": "Large worm-like creatures; one account gives a maggot about 8 feet long and 2 to 3 feet in diameter.",
        "assessment": "Witness summaries in a BAASS field report, not a measured specimen.",
        "inferred": "The 8-foot length is from one recovered account.",
        "prompt": "A large worm-like or maggot-like creature, elongated, about three times longer than it is thick. No face. Plain background.",
    },
    {
        "id": "d174-bird",
        "family": "creatures",
        "title": "Utah pterodactyl-like bird",
        "documents": ["DOW-UAP-D174"],
        "quote": "A prehistoric bird-like creature, described as similar to a pterodactyl and large enough that witnesses feared it could pick them up.",
        "assessment": "Witness summaries in a BAASS field report, not a measured specimen.",
        "inferred": "Wingspan was not measured. Face detail beyond a bird-like body plan is model fill.",
        "prompt": "A large prehistoric bird-like creature similar to a pterodactyl, with wings. Plain background. No human figure required.",
    },
    {
        "id": "d173-figure",
        "family": "creatures",
        "title": "Versailles striped figure, 2009",
        "documents": ["DOW-UAP-D173"],
        "quote": "A figure about five feet tall wearing something horizontally striped, black and white, loose like a down jacket, holding an object to its mouth. Face and hands appeared white; the witness was unsure if that was skin or a mask.",
        "assessment": "BAASS monthly report of a MUFON witness account. Not independently confirmed in the claims.",
        "inferred": "White face and hands are reported, with the witness's own uncertainty. The backpack on the ground is from the recovered source page.",
        "prompt": "A figure about five feet tall in a loose black-and-white horizontally striped jacket, holding a small object to the mouth. Face and hands pale. A backpack on the ground at the feet. Do not add a craft in this plate. Plain background.",
    },
    {
        "id": "d173-triangle",
        "family": "triangles",
        "title": "Versailles upright triangle, 2009",
        "documents": ["DOW-UAP-D173"],
        "quote": "A large upright triangular craft with several different colored flashing lights: silver, green, blue, orange, and red.",
        "assessment": "BAASS monthly report of a MUFON witness account.",
        "inferred": "Shown separately from the striped figure.",
        "prompt": "A large upright triangular craft with several flashing lights in silver, green, blue, orange, and red. No figure in this plate. Night, plain dark background.",
    },
    {
        "id": "d168-egg-craft",
        "family": "affidavit",
        "title": "Affidavit egg-shaped craft",
        "documents": ["DOW-UAP-D168"],
        "quote": "An object about 12 to 15 feet long, not quite as wide, about 6 feet high, more of an egg shape, surface appearing metallic. No windows, portholes, wings, tail, or landing gear visible.",
        "assessment": "A 2002 affidavit quoted inside a 2008 BAASS project plan, describing a 1947 observation.",
        "inferred": "Sparse affidavit description. Lighting was poor.",
        "prompt": "An egg-shaped metallic craft about twice as long as it is high, with no windows, no portholes, no wings, no tail, and no landing gear. Dim indoor light. A small standing adult figure nearby only as a scale reference.",
    },
    {
        "id": "d168-bodies",
        "family": "affidavit",
        "title": "Affidavit bodies with larger heads",
        "documents": ["DOW-UAP-D168"],
        "quote": "Bodies under a canvas tarpaulin. Only the heads extended beyond the covering. Features could not be made out. The heads appeared larger than normal, and the covered form suggested the size of a ten-year-old child.",
        "assessment": "A 2002 affidavit quoted inside a 2008 BAASS project plan. The witness said he could not make out facial features.",
        "inferred": "The heads extend beyond the covering. Facial features were not visible.",
        "prompt": "Two small covered forms under a canvas tarpaulin, only the heads extending past the cloth. Heads larger than a normal proportion. No visible facial features, faces turned away or obscured. Dim hangar light. No text.",
    },
    {
        "id": "d192-craft",
        "family": "structured",
        "title": "Kearney ship on stilts, 1957",
        "documents": ["DOW-UAP-D192"],
        "quote": "A ship on stilts, shiny metal with no seams or rivets, sides and floor transparent, resting on four legs capped with black pads about 12 inches across. About 12 feet in diameter.",
        "assessment": "The preparing officer concluded the incident had no factual basis and attributed it to hallucination.",
        "inferred": "Drawn from the recovered source page. The diameter line is damaged in the scan; 12 feet is the readable figure.",
        "prompt": "A small shiny metal craft about 12 feet across, no seams or rivets, sides transparent, resting on four slanted legs with black circular pads. A small standing adult figure nearby only as a scale reference.",
    },
    {
        "id": "d192-occupants",
        "family": "creatures",
        "title": "Kearney occupants, 1957",
        "documents": ["DOW-UAP-D192"],
        "quote": "Four men about 5 feet tall, dark complected, in subdued browns and blues, brown shoes, narrow-brim hats, and full-length ties. Two women in white blouses and brown skirts, lipstick, short brown hair, matching silver chain necklaces.",
        "assessment": "The preparing officer concluded the incident had no factual basis.",
        "inferred": "Clothing, height, and complexion are from the recovered source page. Fine facial structure beyond those points is model fill.",
        "prompt": "Six ordinary-looking adults: four dark-complected men about five feet tall in brown and blue clothes, brown shoes, narrow-brim hats, and ties, one with a small mustache; two women in white blouses and brown skirts with short brown hair and silver necklaces. Plain background. No craft in this plate.",
    },
    {
        "id": "doe-d005-diamond",
        "family": "structured",
        "title": "Pantex diamond-shaped object, 2015",
        "documents": ["DOE-UAP-D005"],
        "quote": "A diamond shape, more round at the top, approximately 4 feet tall and 2 feet wide at the bottom, colors reported as black, silver, red, and blue. No sound and no identifiable propulsion.",
        "assessment": "No technical conclusion is in the claims. Video was sent for study and showed little detail.",
        "inferred": "Witnesses disagreed on color, so the plate uses a muted mix and the caption says the colors conflicted.",
        "prompt": "A diamond-shaped object, rounder at the top, about twice as tall as it is wide at the bottom, muted silver-gray with no markings. A small standing adult figure nearby only as a scale reference. No propulsion.",
    },
    {
        "id": "d205-half-sphere",
        "family": "discs_and_spheres",
        "title": "Japan golden-tan half sphere, 1956",
        "documents": ["DOW-UAP-D205"],
        "quote": "The upper half of a sphere, golden tan, circular on the bottom, with no metallic reflection despite sunlight.",
        "assessment": "No identification is in the claims. Radar interference was noted.",
        "inferred": "Apparent size was a pencil eraser on the windscreen, so no scale figure.",
        "prompt": "The upper half of a sphere, golden tan, flat and circular on the bottom, matte, no metallic shine. No scale figure.",
    },
    {
        "id": "d245-egg",
        "family": "elongated",
        "title": "Silver Spring egg, 1952",
        "documents": ["DOW-UAP-D245"],
        "quote": "An egg-shaped object, reddish pink in the middle with black dots, a greenish hue around the edges, and a stream of reddish light from the bottom toward the ground.",
        "assessment": "No follow-up identification is in the claims. Diameter was unknown.",
        "inferred": "No physical size, so no scale figure.",
        "prompt": "An egg-shaped object, reddish pink in the middle with black dots, greenish around the edges, and a reddish beam of light shining downward. No scale figure.",
    },
    {
        "id": "fbi-d028-triangle",
        "family": "triangles",
        "title": "Black triangle with corner lights, 2011",
        "documents": ["FBI-UAP-D028"],
        "quote": "A massive black isosceles triangle, about 200 feet long and 100 feet wide, with a car-sized white light in each of its three corners and a grayish graphite area in the middle.",
        "assessment": "No video was obtained and no conclusion is in the claims.",
        "inferred": "Distinct from the featureless 2026 triangle because the corner lights and center patch are stated.",
        "prompt": "A black isosceles triangle, about twice as long as it is wide, with a large white light at each of the three corners and a gray graphite patch in the center. Night. A small standing adult figure nearby only as a scale reference.",
    },
    {
        "id": "d217-ellipses",
        "family": "discs_and_spheres",
        "title": "Four white elliptical objects, 1952",
        "documents": ["DOW-UAP-D217"],
        "quote": "Four elliptical-shaped objects, about one-third the size of a transport aircraft, white, four abreast in close formation, noiseless.",
        "assessment": "The observer was assessed as apparently sincere. No identification is in the claims.",
        "inferred": "Size is comparative, not a measured length. No scale figure.",
        "prompt": "Four white elliptical objects flying four abreast in close formation. No windows, no scale figure.",
    },
]


def generate_one(client: OpenAI, spec: dict) -> dict:
    prompt = f"{STYLE} {spec['prompt']}"
    result = client.images.generate(model="gpt-image-2", prompt=prompt, size="1024x1024", n=1)
    raw = base64.b64decode(result.data[0].b64_json)
    STAGING.mkdir(parents=True, exist_ok=True)
    (STAGING / f"{spec['id']}.png").write_bytes(raw)
    sidecar = {
        "id": spec["id"],
        "title": spec["title"],
        "family": spec["family"],
        "documents": spec["documents"],
        "quote": spec["quote"],
        "assessment": spec["assessment"],
        "inferred": spec["inferred"],
        "image": f"plates/{spec['id']}.png",
        "label": "Hypothetical reconstruction of a reported description.",
        "model": "gpt-image-2",
    }
    (STAGING / f"{spec['id']}.json").write_text(json.dumps(sidecar, indent=2) + "\n")
    return sidecar


def write_manifest(done: list[dict], failed: list[str]) -> None:
    """Publish staged plates only when every requested plate was generated."""
    if failed or len(done) != len(PLATE_SPECS):
        missing = ", ".join(failed) if failed else "incomplete plate set"
        raise SystemExit(f"refusing to replace plates.json; generation incomplete: {missing}")
    PLATES.mkdir(parents=True, exist_ok=True)
    for row in done:
        plate_id = row["id"]
        (PLATES / f"{plate_id}.png").write_bytes((STAGING / f"{plate_id}.png").read_bytes())
        (PLATES / f"{plate_id}.json").write_text(
            (STAGING / f"{plate_id}.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    order = {spec["id"]: index for index, spec in enumerate(PLATE_SPECS)}
    ordered = sorted(done, key=lambda row: order[row["id"]])
    (ROOT / "plates.json").write_text(json.dumps(ordered, indent=2) + "\n")


def main() -> None:
    PLATES.mkdir(parents=True, exist_ok=True)
    client = OpenAI()
    done = []
    failed = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(generate_one, client, spec): spec["id"] for spec in PLATE_SPECS}
        for future in as_completed(futures):
            plate_id = futures[future]
            try:
                sidecar = future.result()
            except Exception as exc:  # noqa: BLE001
                print(f"FAIL {plate_id}: {type(exc).__name__}: {exc}", flush=True)
                failed.append(plate_id)
                continue
            done.append(sidecar)
            print(f"OK {plate_id}", flush=True)
    write_manifest(done, failed)
    print(f"generated {len(done)} of {len(PLATE_SPECS)}")


if __name__ == "__main__":
    main()
