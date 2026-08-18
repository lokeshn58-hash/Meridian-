"""Generate the offline fixture corpus used by FixtureProvider.

Run: python backend/tools/make_fixtures.py

The output is deterministic. The data is synthetic — it is shaped like a real
ECR (East Coast Road, Chennai) corridor pull so the pipeline, scoring spread,
dedupe, exclusions and flag-risk paths all get exercised, but no figure in it
describes a real business.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "data" / "fixtures" / "places_fixture.json"

PRICE = {1: "PRICE_LEVEL_INEXPENSIVE", 2: "PRICE_LEVEL_MODERATE", 3: "PRICE_LEVEL_EXPENSIVE", 4: "PRICE_LEVEL_VERY_EXPENSIVE"}

POSITIVE = [
    "Rooms were clean and the staff were helpful. Good breakfast spread.",
    "Great location right off ECR, easy parking and friendly reception.",
    "Stayed with family, kids loved the pool. Value for money.",
    "Sea facing room was worth it. Wifi worked fine throughout.",
    "Quiet property, good AC, hot water available in the morning.",
]

NEGATIVE = {
    "cleanliness": [
        "Room was dirty, bathroom had hair in the sink. Unhygienic.",
        "Bedsheets had stains and there was a smell in the corridor.",
        "Sutham illai, toilet was dirty when we checked in.",
    ],
    "staff": [
        "Reception staff were rude and unhelpful when we asked for an early check-in.",
        "No response to calls, very poor service at the front desk.",
        "Staff mosam, nobody came even after calling three times.",
    ],
    "maintenance": [
        "AC not working in one room and the geyser had no hot water.",
        "Lift not working, wifi not working for the whole stay.",
        "Thanni varala in the morning, had to ask twice.",
    ],
    "value": [
        "Overpriced for what you get on a weekend. Not worth the rate.",
        "Hidden charges at checkout, they added extra charges for nothing.",
        "Panam waste, better options nearby for the same price.",
    ],
    "safety": [
        "Felt unsafe at night, no security at the gate after 10pm.",
        "Drunk guests in the corridor, not safe for women travellers.",
    ],
    "noise": [
        "Very noisy, traffic noise from ECR all night, could not sleep.",
    ],
}

FRAUD = [
    "Complete scam, they took money in advance and refused refund after cancelling.",
    "Fake photos, room is nothing like what is shown. Total mosadi.",
]

OWNER_REPLIES = [
    "Dear Guest, thank you for your feedback. We regret the inconvenience caused and have "
    "addressed this with our housekeeping team. — Management",
    "Dear Sir, thank you for staying with us. We look forward to welcoming you again. Team",
]

# name, lat, lng, rating, reviews, photos, price_level, primary_type, tags, complaint mix,
# owner reply rate, review recency (days), editorial summary?
SPEC = [
    ("Blue Lagoon Beach Resort", 12.8021, 80.2451, 4.2, 1240, 38, 3, "resort_hotel",
     ["resort", "beach"], ["value"], 0.6, 6, True),
    ("Sea Breeze Beach Resort", 12.7834, 80.2489, 3.6, 820, 9, 2, "resort_hotel",
     ["resort", "beach"], ["cleanliness", "maintenance", "value"], 0.0, 9, False),
    ("Seabreeze Resort ECR", 12.78345, 80.24897, 3.5, 190, 5, 2, "hotel",
     ["resort", "beach"], ["cleanliness"], 0.0, 40, False),
    ("Hotel Marina Grand", 12.8305, 80.2288, 4.5, 2100, 52, 3, "hotel",
     ["hotel", "business"], [], 0.8, 3, True),
    ("Coral Reef Guest House", 12.7712, 80.2503, 3.4, 310, 6, 1, "guest_house",
     ["guest", "house", "budget"], ["cleanliness", "staff"], 0.0, 15, False),
    ("ECR Comfort Service Apartments", 12.8123, 80.2402, 4.0, 180, 14, 2, "extended_stay_hotel",
     ["service", "apartments"], ["maintenance"], 0.2, 12, False),
    ("Golden Sands Resort", 12.7955, 80.2470, 3.8, 640, 11, 2, "resort_hotel",
     ["resort", "beach"], ["value", "noise"], 0.1, 20, False),
    ("Sunrise Lodge", 12.8188, 80.2361, 3.1, 95, 4, 1, "lodging",
     ["lodge", "budget"], ["cleanliness", "maintenance", "staff"], 0.0, 55, False),
    ("Palm Grove Villa", 12.7890, 80.2440, 4.3, 210, 24, 3, "lodging",
     ["villa", "resort"], [], 0.3, 18, False),
    ("Casa Bonita Holiday Home", 12.7745, 80.2512, 4.4, 88, 30, 3, "lodging",
     ["holiday", "home"], [], 0.4, 25, False),
    ("Mahabs Heritage Hotel", 12.6215, 80.1932, 4.1, 470, 22, 2, "hotel",
     ["hotel", "boutique"], ["maintenance"], 0.35, 8, True),
    ("Silver Shore Resort", 12.7601, 80.2528, 3.3, 780, 7, 2, "resort_hotel",
     ["resort", "beach"], ["cleanliness", "staff", "maintenance", "value"], 0.0, 5, False),
    ("The Coastal Inn", 12.8402, 80.2251, 4.4, 150, 19, 2, "hotel",
     ["hotel", "boutique"], [], 0.5, 11, False),
    ("Bay View Service Apartments", 12.8267, 80.2312, 3.9, 60, 8, 2, "extended_stay_hotel",
     ["service", "apartments"], ["value"], 0.0, 30, False),
    ("Kovalam Beach Retreat", 12.7889, 80.2506, 2.9, 12, 3, 1, "lodging",
     ["beach", "budget"], ["cleanliness", "value"], 0.0, 70, False),
    ("Neelankarai Business Hotel", 12.9490, 80.2590, 4.0, 900, 27, 3, "hotel",
     ["hotel", "business"], ["noise"], 0.45, 4, True),
    ("Tiny Stay Rooms", 12.8055, 80.2398, 4.6, 5, 2, 1, "lodging",
     ["lodge", "budget"], [], 0.0, 90, False),
]

BOOKING_HOSTS = {
    "Blue Lagoon Beach Resort": ["https://www.booking.com/hotel/in/blue-lagoon-ecr.html",
                                 "https://www.makemytrip.com/hotels/blue_lagoon-details-chennai.html"],
    "Hotel Marina Grand": ["https://www.booking.com/hotel/in/marina-grand-chennai.html",
                           "https://www.agoda.com/marina-grand/hotel/chennai-in.html",
                           "https://www.makemytrip.com/hotels/marina_grand-details-chennai.html"],
    "Sea Breeze Beach Resort": ["https://www.booking.com/hotel/in/sea-breeze-ecr.html"],
    "Golden Sands Resort": ["https://www.agoda.com/golden-sands-ecr/hotel/chennai-in.html"],
    "Mahabs Heritage Hotel": ["https://www.booking.com/hotel/in/mahabs-heritage.html",
                              "https://www.agoda.com/mahabs-heritage/hotel/mahabalipuram-in.html"],
    "Neelankarai Business Hotel": ["https://www.booking.com/hotel/in/neelankarai-business.html",
                                   "https://www.makemytrip.com/hotels/neelankarai-details-chennai.html"],
}


def build() -> dict:
    rng = random.Random(20260817)
    places = []
    for (name, lat, lng, rating, reviews, photos, price, ptype, tags,
         complaints, reply_rate, recency_days, has_summary) in SPEC:
        slug = name.lower().replace(" ", "-")
        place_id = f"FIXTURE_{slug}"

        review_objs = []
        pool = list(POSITIVE)
        for category in complaints:
            pool.extend(NEGATIVE[category])
        rng.shuffle(pool)
        if name == "Kovalam Beach Retreat":
            # Guarantee the FLAG-RISK path is represented in the corpus.
            pool = FRAUD + pool
        for index, text in enumerate(pool[:5]):
            is_negative = text not in POSITIVE
            body = text
            if rng.random() < reply_rate:
                body = f"{text}\n\nResponse from the owner: {rng.choice(OWNER_REPLIES)}"
            days = recency_days + index * 21
            review_objs.append(
                {
                    "rating": 2 if is_negative else 5,
                    "text": {"text": body, "languageCode": "en"},
                    "originalText": {"text": body, "languageCode": "en"},
                    "relativePublishTimeDescription": (
                        f"{max(1, days // 30)} months ago" if days >= 30 else f"{days} days ago"
                    ),
                    "publishTime": _iso_days_ago(days),
                    "authorAttribution": {"displayName": f"Guest {index + 1}"},
                }
            )

        website = None
        if photos > 5 and rng.random() < 0.7:
            website = f"https://www.{slug.replace('-', '')}.example.in/"

        place = {
            "id": place_id,
            "displayName": {"text": name, "languageCode": "en"},
            "formattedAddress": f"{rng.randint(1, 300)} East Coast Road, Chennai, Tamil Nadu 600{rng.randint(100, 130)}, India",
            "location": {"latitude": lat, "longitude": lng},
            "types": [ptype, "lodging", "point_of_interest", "establishment"],
            "primaryType": ptype,
            "rating": rating,
            "userRatingCount": reviews,
            "priceLevel": PRICE[price],
            "businessStatus": "OPERATIONAL",
            "googleMapsUri": f"https://maps.google.com/?cid={abs(hash(place_id)) % 10**18}",
            "nationalPhoneNumber": f"0{rng.randint(40, 49)} {rng.randint(2000, 4999)} {rng.randint(1000, 9999)}",
            "regularOpeningHours": {"weekdayDescriptions": ["Monday: Open 24 hours"] * 7},
            "photos": [
                {
                    "name": f"places/{place_id}/photos/{i}",
                    "widthPx": 1600 if photos > 8 else 800,
                    "heightPx": 1200 if photos > 8 else 600,
                }
                for i in range(photos)
            ],
            "reviews": review_objs,
            "reservable": price >= 2,
            "servesBreakfast": photos > 8,
            "_fixture_tags": tags,
        }
        if website:
            place["websiteUri"] = website
        if has_summary:
            place["editorialSummary"] = {
                "text": (
                    f"{name} offers air-conditioned rooms with wifi, parking and breakfast, "
                    "a restaurant, and a pool, a short drive from the beach."
                ),
                "languageCode": "en",
            }
        links = BOOKING_HOSTS.get(name)
        if links:
            place["_bookingLinks"] = links
            # Google surfaces partner booking links on some Place records; the
            # fixture mirrors that by putting them where the API would.
            place["placeUri"] = links[0]
        places.append(place)
    return {
        "_synthetic": True,
        "_note": "Synthetic demo corpus. Not real business data. Generated by backend/tools/make_fixtures.py",
        "places": places,
    }


def _iso_days_ago(days: int) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {OUT}")
