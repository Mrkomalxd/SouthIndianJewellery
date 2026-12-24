"""
Svarna Heritage — South Indian Wedding Jewelry Online (Explore, Wishlist, and Shop)
Single-file Flask Backend supporting both AWS Mode (DynamoDB + SNS via EC2 IAM Role)
and Local Demo Mode (persistent JSON storage in instance/demo_data.json).

Security Note:
- Never hardcode AWS access keys or secret keys.
- In AWS mode, Boto3 authenticates strictly via the default credential provider chain
  (EC2 IAM Instance Profile in production).
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import random
import re
import secrets
import threading
import uuid
from decimal import Decimal
from functools import wraps
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

# Optional .env support for non-secret configuration variables
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# AWS SDK (mandatory stack)
import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

# ---------------------------------------------------------------------------
# Configuration (non-secret environment variables only)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
LOCAL_DB_PATH = INSTANCE_DIR / "demo_data.json"

APP_MODE_ENV = os.environ.get("APP_MODE", "auto").strip().lower()
AWS_REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "ap-south-1"
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip()

TABLE_NAMES = {
    "users": os.environ.get("DYNAMODB_USERS_TABLE", "SvarnaUsers"),
    "jewelry": os.environ.get("DYNAMODB_JEWELRY_TABLE", "SvarnaJewelry"),
    "wishlists": os.environ.get("DYNAMODB_WISHLISTS_TABLE", "SvarnaWishlists"),
    "carts": os.environ.get("DYNAMODB_CARTS_TABLE", "SvarnaCarts"),
    "coupons": os.environ.get("DYNAMODB_COUPONS_TABLE", "SvarnaCoupons"),
    "orders": os.environ.get("DYNAMODB_ORDERS_TABLE", "SvarnaOrders"),
    "quiz": os.environ.get("DYNAMODB_QUIZ_TABLE", "SvarnaQuizAttempts"),
    "notifications": os.environ.get("DYNAMODB_NOTIFICATIONS_TABLE", "SvarnaNotifications"),
}

ORDER_STATUSES = [
    "Placed",
    "Confirmed",
    "Crafted & Packed",
    "Shipped",
    "Delivered",
    "Cancelled",
]

CATEGORIES = [
    "Temple Haram",
    "Coin Necklace",
    "Mango Necklace",
    "Heritage Mala",
    "Waist Belt",
    "Earrings",
    "Armlet",
    "Bangles",
    "Bridal Set",
]

TRADITIONS = [
    "Tamil Nadu",
    "Kerala",
    "Andhra Pradesh",
    "Karnataka",
]

OCCASIONS = [
    "Muhurtham",
    "Reception",
    "Engagement",
    "Sangeet",
    "Festive Bridal",
]

GST_RATE = 0.03  # 3% GST standard for gold jewelry in India
FREE_SHIPPING_THRESHOLD = 75000
STANDARD_SHIPPING_FEE = 1500
LOW_STOCK_THRESHOLD = 2

app = Flask(__name__, instance_path=str(INSTANCE_DIR))
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["JSON_SORT_KEYS"] = False


# ---------------------------------------------------------------------------
# Helpers & Data Conversion
# ---------------------------------------------------------------------------
def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def format_inr(value: float | int) -> str:
    """Format a number in Indian numbering system (e.g., 2,85,000)."""
    n = int(round(float(value)))
    neg = n < 0
    s = str(abs(n))
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        s = ",".join(reversed(groups)) + "," + last3
    return f"{'-' if neg else ''}₹{s}"


app.jinja_env.filters["inr"] = format_inr


def to_native(obj: Any) -> Any:
    """Recursively convert DynamoDB Decimal objects to int/float."""
    if isinstance(obj, list):
        return [to_native(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_native(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    return obj


def to_dynamodb(obj: Any) -> Any:
    """Recursively convert Python floats to Decimal for DynamoDB writes."""
    if isinstance(obj, list):
        return [to_dynamodb(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_dynamodb(v) for k, v in obj.items()}
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return Decimal(str(obj))
    return obj


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def is_valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()))


def safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Authentic South Indian Bridal Jewelry Seed Data & Heritage Quiz Bank
# ---------------------------------------------------------------------------
QUIZ_BANK: list[dict[str, Any]] = [
    {
        "id": "q1",
        "question": "What does the word 'Kasu' refer to in a traditional Tamil Nadu Kasu Mala?",
        "options": [
            "Stamped gold coins overlapping along the collar",
            "Green glass-cut leaf pendants",
            "Unpolished sea pearls from Tuticorin",
            "Carved temple bell drops",
        ],
        "answer": 0,
        "explanation": "Kasu means 'coin' in Tamil. A Kasu Mala links overlapping 22K gold coins stamped with Goddess Lakshmi to symbolize prosperity and abundance.",
        "tradition": "Tamil Nadu",
    },
    {
        "id": "q2",
        "question": "Which iconic Kerala bridal necklace features vivid emerald-green leaf-shaped motifs framed in gold?",
        "options": [
            "Oddiyanam",
            "Palakka Mala",
            "Bottu Mala",
            "Vanki",
        ],
        "answer": 1,
        "explanation": "The Palakka Mala (meaning 'leaf' or 'stone') is a signature Kerala heirloom crafted with green glass or enamel leaves symbolizing fertility and nature.",
        "tradition": "Kerala",
    },
    {
        "id": "q3",
        "question": "In South Indian bridal traditions, what is the auspicious shape of a 'Manga Mala' motif?",
        "options": [
            "Sacred Lotus",
            "Mango (Paisley)",
            "Crescent Moon",
            "Conch Shell",
        ],
        "answer": 1,
        "explanation": "'Manga' translates to mango. Interlocking mango motifs studded with Kemp rubies and emeralds celebrate love, renewal, and auspicious beginnings.",
        "tradition": "Tamil Nadu",
    },
    {
        "id": "q4",
        "question": "Which ornate piece is worn around a bride's waist over her Kanchipuram saree to hold the pleats gracefully?",
        "options": [
            "Nethichutti",
            "Jimikki",
            "Oddiyanam (Vaddanam)",
            "Mullamottu Mala",
        ],
        "answer": 2,
        "explanation": "Known as Oddiyanam in Tamil Nadu/Kerala and Vaddanam in Andhra Pradesh/Karnataka, this sculpted waist belt crowns the bridal silhouette.",
        "tradition": "Pan-South Indian",
    },
    {
        "id": "q5",
        "question": "What natural flower inspires Kerala's delicate 'Mullamottu Mala'?",
        "options": [
            "Jasmine buds",
            "Hibiscus petals",
            "Marigold blooms",
            "Champaka flowers",
        ],
        "answer": 0,
        "explanation": "'Mullamottu' means jasmine bud in Malayalam. Its repeating pointed gold links mirror fresh jasmine garlands woven for weddings.",
        "tradition": "Kerala",
    },
    {
        "id": "q6",
        "question": "Traditional 'Kemp' stones widely used in South Indian temple jewelry are celebrated for which signature color?",
        "options": [
            "Deep crimson ruby-red",
            "Midnight sapphire blue",
            "Pastel blush pink",
            "Smoky amber yellow",
        ],
        "answer": 0,
        "explanation": "Historically mined or foil-backed deep red cabochon stones, Kemp rubies glow richly against warm 22K antique temple gold.",
        "tradition": "Tamil Nadu",
    },
    {
        "id": "q7",
        "question": "How is a traditional South Indian 'Vanki' bridal armlet uniquely shaped?",
        "options": [
            "A spiral coiled serpent",
            "An inverted-V crest resting on the upper arm",
            "A flat hinged cuff with turquoise",
            "A braided chain worn on the ankle",
        ],
        "answer": 1,
        "explanation": "The Vanki forms a graceful inverted-V peak crowned with peacock or Lakshmi motifs, worn traditionally on the upper arms of South Indian brides.",
        "tradition": "Andhra Pradesh & Tamil Nadu",
    },
    {
        "id": "q8",
        "question": "Which traditional ornament rests at the parting of the bride's hair on her forehead?",
        "options": [
            "Nethichutti (Maang Tikka)",
            "Kasu Mala",
            "Kada Bangle",
            "Bottu Mala",
        ],
        "answer": 0,
        "explanation": "The Nethichutti frames the bride's forehead and symbolizes the Ajna chakra — wisdom, intuition, and harmony in married life.",
        "tradition": "Tamil Nadu",
    },
    {
        "id": "q9",
        "question": "What does 'Nagas' (or Nakshi) craftsmanship specialize in?",
        "options": [
            "Deep three-dimensional repoussé sculpting of deities and peacocks",
            "Enamel painting with blue glass powder",
            "Machine laser-cutting hollow tubes",
            "Braiding colored silk threads into rings",
        ],
        "answer": 0,
        "explanation": "Nagas/Nakshi artisans hand-hammer and chisel 22K gold sheets into extraordinary three-dimensional sculptures of Goddess Lakshmi, swans, and yali motifs.",
        "tradition": "Tamil Nadu & Andhra Pradesh",
    },
    {
        "id": "q10",
        "question": "Which Telugu and Kannada bridal necklace is composed of ornate embossed round gold discs ('bottu')?",
        "options": [
            "Bottu Mala",
            "Palakka Mala",
            "Jhumka",
            "Muthu Haram",
        ],
        "answer": 0,
        "explanation": "A Bottu Mala takes its name from 'bottu' (bindi), symbolizing auspicious energy with rows of intricately bordered round gold discs.",
        "tradition": "Andhra Pradesh & Karnataka",
    },
    {
        "id": "q11",
        "question": "What is the standard gold purity hallmark used for heirloom South Indian bridal jewelry?",
        "options": [
            "9K (375)",
            "14K (585)",
            "22K (916 BIS Hallmarked)",
            "10K (417)",
        ],
        "answer": 2,
        "explanation": "22K (916) gold offers the rich warm yellow hue revered in South Indian weddings while retaining strength for intricate temple carvings.",
        "tradition": "Pan-South Indian",
    },
    {
        "id": "q12",
        "question": "Which iconic bell-shaped South Indian earrings are often draped with pearl clusters around the rim?",
        "options": [
            "Studs",
            "Temple Jhumkas (Jimikki)",
            "Cuffs",
            "Hoops",
        ],
        "answer": 1,
        "explanation": "Jimikki or Temple Jhumkas feature carved Lakshmi or lotus studs above sculpted dome bells edged with shimmering South Sea pearl drops.",
        "tradition": "Pan-South Indian",
    },
]


def build_seed_data() -> dict[str, Any]:
    now = utc_now_iso()
    expires_promo = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=180)).date().isoformat()
    admin_id = "user-admin-001"
    customer_id = "user-cust-001"

    jewelry = [
        {
            "item_id": "SV-HR-001",
            "name": "Thanjavur Lakshmi Temple Haram",
            "slug": "thanjavur-lakshmi-temple-haram",
            "category": "Temple Haram",
            "tradition": "Tamil Nadu",
            "occasion": "Muhurtham",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 74.5,
            "stones": "Kemp Rubies & South Sea Pearls",
            "price_inr": 285000,
            "stock": 4,
            "badge": "Bestseller",
            "featured": True,
            "image_url": "/static/images/lakshmi-haram.jpg",
            "heritage_story": (
                "Hand-sculpted using centuries-old Thanjavur Nagas repoussé artistry, this grand long haram "
                "honors Goddess Lakshmi seated upon a blooming sacred lotus. Artisans spend over 180 hours "
                "chasing fine relief contours and giving the 22K gold its warm temple heirloom patina."
            ),
            "motif_symbolism": "Goddess Lakshmi signifies prosperity and grace; flanking peacocks represent joy and eternal devotion.",
            "care_tips": "Store flat in a velvet-lined box away from perfumes. Gently wipe with a dry chamois cloth after each ceremony.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-KM-002",
            "name": "Kanchipuram Royal Kasu Mala",
            "slug": "kanchipuram-royal-kasu-mala",
            "category": "Coin Necklace",
            "tradition": "Tamil Nadu",
            "occasion": "Muhurtham",
            "metal": "Antique Matte Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 51.2,
            "stones": "Pure Carved Gold Coins",
            "price_inr": 195000,
            "stock": 6,
            "badge": "Heirloom",
            "featured": True,
            "image_url": "/static/images/kasu-mala.svg",
            "heritage_story": (
                "Inspired by royal silk weavers and temple treasuries of Kanchipuram, this Kasu Mala unites "
                "64 meticulously stamped overlapping gold coins that drape effortlessly along the collarbone "
                "over a crisp zari-bordered saree."
            ),
            "motif_symbolism": "Each Lakshmi-embossed gold coin (kasu) embodies abundance, auspicious fortune, and unbroken lineage.",
            "care_tips": "Lay flat when storing to preserve the delicate coin overlap links; avoid bending tightly.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-MM-003",
            "name": "Madurai Kemp Manga Mala",
            "slug": "madurai-kemp-manga-mala",
            "category": "Mango Necklace",
            "tradition": "Tamil Nadu",
            "occasion": "Muhurtham",
            "metal": "Antique Temple Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 63.8,
            "stones": "Deep Kemp Rubies & Emeralds",
            "price_inr": 242000,
            "stock": 5,
            "badge": "Signature",
            "featured": True,
            "image_url": "/static/images/manga-mala.svg",
            "heritage_story": (
                "A timeless Madurai bridal favorite, our Manga Mala links sculpted mango-shaped pendants set "
                "with richly hued cabochon Kemp rubies and emerald accents. Hand-burnished bezels lend "
                "luminous contrast against bridal crimson and gold silks."
            ),
            "motif_symbolism": "The sacred mango (manga) motif is revered in Tamil poetry as a blessing of fertility, sweetness, and renewal.",
            "care_tips": "Keep away from ultrasonic cleaners to protect foil-backed Kemp stones; clean with a soft dry brush.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-OD-004",
            "name": "Gajalakshmi Peacock Oddiyanam",
            "slug": "gajalakshmi-peacock-oddiyanam",
            "category": "Waist Belt",
            "tradition": "Tamil Nadu",
            "occasion": "Muhurtham",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 98.4,
            "stones": "Kemp Rubies & Gold Ghungroos",
            "price_inr": 385000,
            "stock": 2,
            "badge": "Limited",
            "featured": True,
            "image_url": "/static/images/oddiyanam.svg",
            "heritage_story": (
                "An architectural bridal centerpiece, this curved temple Oddiyanam (Vaddanam) anchors the "
                "drape of a Kanchipuram saree with poise. Hand-carved dancing peacocks frame a central "
                "Gajalakshmi medallion finished with dainty gold bead drops."
            ),
            "motif_symbolism": "Elephants flanking Lakshmi symbolize regal strength and protection; rhythmic ghungroos celebrate joy.",
            "care_tips": "Fasten the adjustable inner silk cord gently and wrap in muslin before placing in its rigid case.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-JH-005",
            "name": "Chettinad Nagas Temple Jhumkas",
            "slug": "chettinad-nagas-temple-jhumkas",
            "category": "Earrings",
            "tradition": "Tamil Nadu",
            "occasion": "Reception",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 18.6,
            "stones": "Kemp Rubies & Natural Pearls",
            "price_inr": 68500,
            "stock": 9,
            "badge": "Popular",
            "featured": True,
            "image_url": "/static/images/jhumka-earrings.svg",
            "heritage_story": (
                "Crafted in the heritage workshops inspired by Chettinad mansions, these grand bell-shaped "
                "Jimikki earrings pair Lakshmi stud tops with scalloped dome bells rimmed by lustrous South "
                "Sea pearl clusters that sway gracefully with every movement."
            ),
            "motif_symbolism": "The sacred temple bell resonates with celebratory auspiciousness and harmony.",
            "care_tips": "Wipe pearl drops delicately after wear and store earrings in individual cushioned pouches.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-PK-006",
            "name": "Thrissur Emerald Palakka Mala",
            "slug": "thrissur-emerald-palakka-mala",
            "category": "Heritage Mala",
            "tradition": "Kerala",
            "occasion": "Muhurtham",
            "metal": "Bright Traditional Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 32.0,
            "stones": "Traditional Green Palakka Glass-Cut",
            "price_inr": 118000,
            "stock": 7,
            "badge": "Kerala Classic",
            "featured": True,
            "image_url": "/static/images/palakka-mala.jpg",
            "heritage_story": (
                "Born in Thrissur's celebrated goldsmith guilds, the Palakka Mala shines vividly against "
                "ivory-and-gold Kerala Kasavu sarees. Translucent emerald leaf links are hand-encased in "
                "fine beaded 22K gold bezels."
            ),
            "motif_symbolism": "Verdant leaves represent harmony with nature, new beginnings, and lifelong serenity.",
            "care_tips": "Avoid heat and harsh chemicals so the emerald lacquer retains its signature jewel-like glow.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-VK-007",
            "name": "Chola Peacock Vanki Armlet",
            "slug": "chola-peacock-vanki-armlet",
            "category": "Armlet",
            "tradition": "Andhra Pradesh",
            "occasion": "Muhurtham",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 24.5,
            "stones": "Kemp Rubies & Uncut Polki",
            "price_inr": 92000,
            "stock": 5,
            "badge": "Artisan Pick",
            "featured": False,
            "image_url": "/static/images/vanki-armlet.svg",
            "heritage_story": (
                "Echoing Chola bronze silhouettes, this inverted-V Vanki (Bajuband) rests gracefully over "
                "silk blouse sleeves. Delicate peacock filigree surrounds a glowing uncut polki focal "
                "stone and ruby crest."
            ),
            "motif_symbolism": "The upward chevron embodies auspicious ascension and royal poise.",
            "care_tips": "Adjust rear silk tie securely without forcing the carved gold arch.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-ML-008",
            "name": "Travancore Mullamottu Mala",
            "slug": "travancore-mullamottu-mala",
            "category": "Heritage Mala",
            "tradition": "Kerala",
            "occasion": "Engagement",
            "metal": "Warm 22K Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 38.4,
            "stones": "Pure Gold Granulation",
            "price_inr": 146000,
            "stock": 6,
            "badge": "New Arrival",
            "featured": False,
            "image_url": "/static/images/mullamottu-mala.svg",
            "heritage_story": (
                "Beloved across Travancore royal households, the Mullamottu Mala arranges sculpted jasmine "
                "buds in rhythmic graduated arcs. Lightweight yet unmistakably regal, it layers beautifully "
                "with both short chokers and long harams."
            ),
            "motif_symbolism": "Fresh jasmine buds evoke purity, fragrance, and heartfelt devotion during wedding vows.",
            "care_tips": "Store separated from stone-studded pieces to keep the glossy bud tips mirror-smooth.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-NT-009",
            "name": "Bridal Kemp Choker & Nethichutti Set",
            "slug": "bridal-kemp-choker-nethichutti-set",
            "category": "Bridal Set",
            "tradition": "Tamil Nadu",
            "occasion": "Reception",
            "metal": "Antique Temple Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 43.2,
            "stones": "Burma-Tone Kemp Rubies & Pearls",
            "price_inr": 164000,
            "stock": 4,
            "badge": "Curated Pair",
            "featured": True,
            "image_url": "/static/images/nethichutti.svg",
            "heritage_story": (
                "A luminous paired ensemble featuring a close-fitting scalloped Kemp ruby choker and a "
                "matching Nethichutti (maang tikka) designed to frame the bride's face in coordinated antique "
                "gold warmth."
            ),
            "motif_symbolism": "The forehead ornament honors wisdom (Ajna chakra) while the collar choker signifies protection.",
            "care_tips": "Coil the delicate tikka chain inside a separate compartment to prevent tangling.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-BG-010",
            "name": "Pache Kemp Lakshmi Kada Bangles (Pair)",
            "slug": "pache-kemp-lakshmi-kada-bangles",
            "category": "Bangles",
            "tradition": "Karnataka",
            "occasion": "Sangeet",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 36.8,
            "stones": "Cabochon Rubies & Emeralds",
            "price_inr": 132000,
            "stock": 8,
            "badge": "Pair",
            "featured": False,
            "image_url": "/static/images/kemp-bangles.jpg",
            "heritage_story": (
                "Worn as statement guards alongside glass bridal bangles, this Mysuru-inspired pair of "
                "screw-clasp Kadas showcases rich ruby Kemp rows alternating with emerald highlights and "
                "petite Lakshmi medallions."
            ),
            "motif_symbolism": "Unbroken circles represent eternal union; emerald accents honor fertility and vitality.",
            "care_tips": "Open screw clasps gently and check threading periodically before festive wear.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-BM-011",
            "name": "Tirumala Heritage Bottu Mala",
            "slug": "tirumala-heritage-bottu-mala",
            "category": "Coin Necklace",
            "tradition": "Andhra Pradesh",
            "occasion": "Muhurtham",
            "metal": "Antique Yellow Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 46.5,
            "stones": "Kemp Ruby Center Medallion",
            "price_inr": 178000,
            "stock": 3,
            "badge": "Regional Gem",
            "featured": False,
            "image_url": "/static/images/bottu-mala.jpg",
            "heritage_story": (
                "A prized heirloom across Andhra and Karnataka families, this Bottu Mala frames rows of "
                "finely embossed circular gold discs around a radiant ruby-set lotus pendant, capturing "
                "warm golden reflections from every angle."
            ),
            "motif_symbolism": "'Bottu' echoes the sacred bindi — invoking auspicious light, grace, and blessings.",
            "care_tips": "Store flat in acid-free tissue inside its heritage box to preserve crisp gold embossing.",
            "created_at": now,
            "updated_at": now,
        },
        {
            "item_id": "SV-BR-012",
            "name": "Grand Kanchipuram Muhurtham Heirloom Set",
            "slug": "grand-kanchipuram-muhurtham-heirloom-set",
            "category": "Bridal Set",
            "tradition": "Tamil Nadu",
            "occasion": "Muhurtham",
            "metal": "Antique Temple Gold",
            "purity": "22K (916 BIS)",
            "weight_grams": 112.0,
            "stones": "Kemp Rubies, Emeralds & Pearls",
            "price_inr": 425000,
            "stock": 2,
            "badge": "Collector Edition",
            "featured": True,
            "image_url": "/static/images/hero-bridal.jpg",
            "heritage_story": (
                "Our flagship bridal trousseau ensemble uniting a Lakshmi long haram, matching Kasu collar "
                "necklace, Nagas bell jhumkas, and sculpted temple waist belt — curated together by master "
                "karigars for a cohesive South Indian wedding look."
            ),
            "motif_symbolism": "Combines Lakshmi, lotus, coin, and peacock motifs into a complete blessing of prosperity and beauty.",
            "care_tips": "Includes custom multi-tray heirloom wooden box and complimentary annual heritage inspection.",
            "created_at": now,
            "updated_at": now,
        },
    ]

    users = [
        {
            "user_id": admin_id,
            "name": "Meenakshi Sundaram",
            "email": "admin@svarnaheritage.in",
            "password_hash": generate_password_hash("Heritage@2026"),
            "role": "admin",
            "phone": "+91 98400 11223",
            "created_at": now,
        },
        {
            "user_id": customer_id,
            "name": "Ananya Krishnan",
            "email": "ananya@example.com",
            "password_hash": generate_password_hash("Bridal@2026"),
            "role": "customer",
            "phone": "+91 98401 44556",
            "created_at": now,
        },
    ]

    coupons = [
        {
            "coupon_code": "BRIDALWELCOME",
            "owner_id": "PUBLIC",
            "discount_percent": 10,
            "min_order_inr": 25000,
            "max_discount_inr": 15000,
            "source": "promo",
            "used": False,
            "used_order_id": "",
            "expires_at": expires_promo,
            "description": "Welcome bridal privilege — 10% off orders above ₹25,000 (up to ₹15,000 off).",
            "created_at": now,
        }
    ]

    sample_order_id = "ORD-SV-20261201"
    orders = [
        {
            "owner_id": customer_id,
            "order_id": sample_order_id,
            "customer_name": "Ananya Krishnan",
            "customer_email": "ananya@example.com",
            "customer_phone": "+91 98401 44556",
            "shipping_address": "18 Luz Church Road, Mylapore, Chennai, Tamil Nadu 600004",
            "ceremony_date": "2027-02-14",
            "gift_note": "Blessings for the Muhurtham morning!",
            "payment_method": "UPI",
            "items": [
                {
                    "item_id": "SV-JH-005",
                    "name": "Chettinad Nagas Temple Jhumkas",
                    "price_inr": 68500,
                    "quantity": 1,
                    "line_total_inr": 68500,
                    "image_url": "/static/images/jhumka-earrings.svg",
                    "purity": "22K (916 BIS)",
                }
            ],
            "subtotal_inr": 68500,
            "coupon_code": "BRIDALWELCOME",
            "discount_inr": 6850,
            "gst_inr": 1850,
            "shipping_inr": 1500,
            "total_inr": 65000,
            "status": "Confirmed",
            "created_at": now,
            "updated_at": now,
        }
    ]

    notifications = [
        {
            "notification_id": "NTF-SEED-001",
            "event_type": "ORDER_PLACED",
            "recipient": "ananya@example.com",
            "subject": f"Svarna Heritage Order Confirmed — {sample_order_id}",
            "message": (
                f"Dear Ananya Krishnan, your bridal order {sample_order_id} totaling ₹65,000 "
                "has been received with coupon BRIDALWELCOME (saved ₹6,850)."
            ),
            "channel": "LOCAL_SIMULATION",
            "status": "SIMULATED",
            "sns_message_id": "local-sim-seed-001",
            "metadata": {"order_id": sample_order_id, "owner_id": customer_id},
            "created_at": now,
        },
        {
            "notification_id": "NTF-SEED-002",
            "event_type": "LOW_STOCK_ALERT",
            "recipient": "store-ops@svarnaheritage.in",
            "subject": "Low Stock Alert — Collector Edition Sets (2 left)",
            "message": "SV-OD-004 (Gajalakshmi Peacock Oddiyanam) and SV-BR-012 (Grand Kanchipuram Set) have 2 units remaining.",
            "channel": "LOCAL_SIMULATION",
            "status": "SIMULATED",
            "sns_message_id": "local-sim-seed-002",
            "metadata": {"item_ids": ["SV-OD-004", "SV-BR-012"]},
            "created_at": now,
        },
    ]

    wishlists = [
        {
            "owner_id": customer_id,
            "item_id": "SV-HR-001",
            "added_at": now,
            "price_alert_enabled": True,
        },
        {
            "owner_id": customer_id,
            "item_id": "SV-PK-006",
            "added_at": now,
            "price_alert_enabled": False,
        },
    ]

    return {
        "users": users,
        "jewelry": jewelry,
        "wishlists": wishlists,
        "carts": [],
        "coupons": coupons,
        "orders": orders,
        "quiz_attempts": [],
        "notifications": notifications,
    }


# ---------------------------------------------------------------------------
# Data Access Layer: LocalJSONStore vs AWSDynamoDBStore
# ---------------------------------------------------------------------------
class StoreError(Exception):
    """Domain-safe storage exception returned cleanly as JSON."""

    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class LocalJSONStore:
    """Thread-safe persistent JSON storage inside instance/demo_data.json."""

    mode = "local"

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self._lock = threading.RLock()
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        with self._lock:
            if not self.filepath.exists():
                self._write(build_seed_data())
            else:
                try:
                    data = self._read()
                    # Ensure all top-level collections exist
                    seed = build_seed_data()
                    changed = False
                    for key in seed:
                        if key not in data:
                            data[key] = seed[key]
                            changed = True
                    if changed:
                        self._write(data)
                except (json.JSONDecodeError, OSError):
                    self._write(build_seed_data())

    def _read(self) -> dict[str, Any]:
        with self.filepath.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write(self, data: dict[str, Any]) -> None:
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.filepath.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        tmp_path.replace(self.filepath)

    # Users
    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next((copy.deepcopy(u) for u in self._read()["users"] if u["user_id"] == user_id), None)

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        email_l = email.strip().lower()
        with self._lock:
            return next(
                (copy.deepcopy(u) for u in self._read()["users"] if u["email"].lower() == email_l),
                None,
            )

    def create_user(self, user: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            data["users"].append(copy.deepcopy(user))
            self._write(data)
            return copy.deepcopy(user)

    # Jewelry
    def list_jewelry(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._read()["jewelry"])

    def get_jewelry(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next((copy.deepcopy(i) for i in self._read()["jewelry"] if i["item_id"] == item_id), None)

    def put_jewelry(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            items = data["jewelry"]
            for idx, existing in enumerate(items):
                if existing["item_id"] == item["item_id"]:
                    items[idx] = copy.deepcopy(item)
                    self._write(data)
                    return copy.deepcopy(item)
            items.append(copy.deepcopy(item))
            self._write(data)
            return copy.deepcopy(item)

    def delete_jewelry(self, item_id: str) -> bool:
        with self._lock:
            data = self._read()
            orig_len = len(data["jewelry"])
            data["jewelry"] = [i for i in data["jewelry"] if i["item_id"] != item_id]
            if len(data["jewelry"]) != orig_len:
                self._write(data)
                return True
            return False

    # Wishlists
    def list_wishlist(self, owner_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(w) for w in self._read()["wishlists"] if w["owner_id"] == owner_id]

    def put_wishlist_item(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            for idx, w in enumerate(data["wishlists"]):
                if w["owner_id"] == entry["owner_id"] and w["item_id"] == entry["item_id"]:
                    data["wishlists"][idx] = copy.deepcopy(entry)
                    self._write(data)
                    return copy.deepcopy(entry)
            data["wishlists"].append(copy.deepcopy(entry))
            self._write(data)
            return copy.deepcopy(entry)

    def delete_wishlist_item(self, owner_id: str, item_id: str) -> bool:
        with self._lock:
            data = self._read()
            orig_len = len(data["wishlists"])
            data["wishlists"] = [
                w for w in data["wishlists"] if not (w["owner_id"] == owner_id and w["item_id"] == item_id)
            ]
            if len(data["wishlists"]) != orig_len:
                self._write(data)
                return True
            return False

    # Carts
    def list_cart(self, owner_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(c) for c in self._read()["carts"] if c["owner_id"] == owner_id]

    def put_cart_item(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            for idx, c in enumerate(data["carts"]):
                if c["owner_id"] == entry["owner_id"] and c["item_id"] == entry["item_id"]:
                    data["carts"][idx] = copy.deepcopy(entry)
                    self._write(data)
                    return copy.deepcopy(entry)
            data["carts"].append(copy.deepcopy(entry))
            self._write(data)
            return copy.deepcopy(entry)

    def delete_cart_item(self, owner_id: str, item_id: str) -> bool:
        with self._lock:
            data = self._read()
            orig_len = len(data["carts"])
            data["carts"] = [
                c for c in data["carts"] if not (c["owner_id"] == owner_id and c["item_id"] == item_id)
            ]
            if len(data["carts"]) != orig_len:
                self._write(data)
                return True
            return False

    def clear_cart(self, owner_id: str) -> None:
        with self._lock:
            data = self._read()
            data["carts"] = [c for c in data["carts"] if c["owner_id"] != owner_id]
            self._write(data)

    # Coupons
    def get_coupon(self, code: str) -> dict[str, Any] | None:
        code_u = code.strip().upper()
        with self._lock:
            return next(
                (copy.deepcopy(c) for c in self._read()["coupons"] if c["coupon_code"].upper() == code_u),
                None,
            )

    def list_coupons(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            coupons = self._read()["coupons"]
            if owner_id is None:
                return copy.deepcopy(coupons)
            return [
                copy.deepcopy(c)
                for c in coupons
                if c.get("owner_id") in (owner_id, "PUBLIC")
            ]

    def put_coupon(self, coupon: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            for idx, existing in enumerate(data["coupons"]):
                if existing["coupon_code"].upper() == coupon["coupon_code"].upper():
                    data["coupons"][idx] = copy.deepcopy(coupon)
                    self._write(data)
                    return copy.deepcopy(coupon)
            data["coupons"].append(copy.deepcopy(coupon))
            self._write(data)
            return copy.deepcopy(coupon)

    def delete_coupon(self, code: str) -> bool:
        code_u = code.strip().upper()
        with self._lock:
            data = self._read()
            orig = len(data["coupons"])
            data["coupons"] = [c for c in data["coupons"] if c["coupon_code"].upper() != code_u]
            if len(data["coupons"]) != orig:
                self._write(data)
                return True
            return False

    # Orders
    def put_order(self, order: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            for idx, existing in enumerate(data["orders"]):
                if existing["order_id"] == order["order_id"]:
                    data["orders"][idx] = copy.deepcopy(order)
                    self._write(data)
                    return copy.deepcopy(order)
            data["orders"].append(copy.deepcopy(order))
            self._write(data)
            return copy.deepcopy(order)

    def list_orders(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            orders = self._read()["orders"]
            if owner_id is not None:
                orders = [o for o in orders if o["owner_id"] == owner_id]
            return sorted(copy.deepcopy(orders), key=lambda x: x.get("created_at", ""), reverse=True)

    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next((copy.deepcopy(o) for o in self._read()["orders"] if o["order_id"] == order_id), None)

    # Quiz Attempts
    def put_quiz_attempt(self, attempt: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            data["quiz_attempts"].append(copy.deepcopy(attempt))
            self._write(data)
            return copy.deepcopy(attempt)

    def list_quiz_attempts(self, owner_id: str) -> list[dict[str, Any]]:
        with self._lock:
            attempts = [copy.deepcopy(a) for a in self._read()["quiz_attempts"] if a["owner_id"] == owner_id]
            return sorted(attempts, key=lambda x: x.get("created_at", ""), reverse=True)

    # Notifications
    def put_notification(self, notification: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read()
            data["notifications"].insert(0, copy.deepcopy(notification))
            # Retain latest 200 entries
            data["notifications"] = data["notifications"][:200]
            self._write(data)
            return copy.deepcopy(notification)

    def list_notifications(self, recipient: str | None = None, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read()["notifications"]
            if recipient or owner_id:
                filtered = []
                for n in items:
                    meta = n.get("metadata") or {}
                    if (recipient and n.get("recipient", "").lower() == recipient.lower()) or (
                        owner_id and meta.get("owner_id") == owner_id
                    ):
                        filtered.append(n)
                items = filtered
            return sorted(copy.deepcopy(items), key=lambda x: x.get("created_at", ""), reverse=True)

    def reassign_guest_data(self, guest_id: str, user_id: str) -> None:
        """Merge guest wishlist, cart, coupons, and quiz history into a signed-in user."""
        if not guest_id or guest_id == user_id:
            return
        with self._lock:
            data = self._read()
            changed = False

            # Merge wishlists
            existing_wish = {w["item_id"] for w in data["wishlists"] if w["owner_id"] == user_id}
            new_wish = []
            for w in data["wishlists"]:
                if w["owner_id"] == guest_id:
                    changed = True
                    if w["item_id"] not in existing_wish:
                        w["owner_id"] = user_id
                        existing_wish.add(w["item_id"])
                        new_wish.append(w)
                else:
                    new_wish.append(w)
            data["wishlists"] = new_wish

            # Merge carts (sum quantities up to item stock)
            user_cart_map = {c["item_id"]: c for c in data["carts"] if c["owner_id"] == user_id}
            new_cart = [c for c in data["carts"] if c["owner_id"] != guest_id]
            stock_map = {j["item_id"]: int(j.get("stock", 1)) for j in data["jewelry"]}
            for c in data["carts"]:
                if c["owner_id"] == guest_id:
                    changed = True
                    max_q = max(1, stock_map.get(c["item_id"], 1))
                    if c["item_id"] in user_cart_map:
                        user_cart_map[c["item_id"]]["quantity"] = min(
                            max_q, int(user_cart_map[c["item_id"]]["quantity"]) + int(c["quantity"])
                        )
                    else:
                        c["owner_id"] = user_id
                        c["quantity"] = min(max_q, int(c["quantity"]))
                        new_cart.append(c)
            data["carts"] = new_cart

            # Reassign quiz coupons, attempts, and guest orders
            for col in ("coupons", "quiz_attempts", "orders"):
                for rec in data[col]:
                    if rec.get("owner_id") == guest_id:
                        rec["owner_id"] = user_id
                        changed = True

            for n in data["notifications"]:
                meta = n.get("metadata") or {}
                if meta.get("owner_id") == guest_id:
                    meta["owner_id"] = user_id
                    n["metadata"] = meta
                    changed = True

            if changed:
                self._write(data)


class AWSDynamoDBStore:
    """Amazon DynamoDB backend using Boto3 default credential provider chain (IAM Role on EC2)."""

    mode = "aws"

    def __init__(self, region: str, table_names: dict[str, str]):
        self.region = region
        self.table_names = table_names
        cfg = BotoConfig(
            region_name=region,
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 2, "mode": "standard"},
        )
        # Uses EC2 IAM instance profile / default credential chain — never hardcoded keys
        self.dynamodb = boto3.resource("dynamodb", region_name=region, config=cfg)
        self.tables = {k: self.dynamodb.Table(name) for k, name in table_names.items()}

    def verify_connectivity(self) -> None:
        self.tables["jewelry"].load()

    def seed_if_empty(self) -> None:
        """Seed initial South Indian bridal catalog & welcome promo if DynamoDB tables are empty."""
        try:
            resp = self.tables["jewelry"].scan(Limit=1)
            if resp.get("Items"):
                return
            seed = build_seed_data()
            with self.tables["jewelry"].batch_writer() as batch:
                for item in seed["jewelry"]:
                    batch.put_item(Item=to_dynamodb(item))
            for user in seed["users"]:
                if not self.get_user_by_email(user["email"]):
                    self.tables["users"].put_item(Item=to_dynamodb(user))
            for coupon in seed["coupons"]:
                self.tables["coupons"].put_item(Item=to_dynamodb(coupon))
        except (ClientError, BotoCoreError) as exc:
            app.logger.warning("DynamoDB seed skipped: %s", exc)

    def _handle_aws_error(self, action: str, exc: Exception) -> StoreError:
        if isinstance(exc, NoCredentialsError):
            return StoreError(
                "AWS credentials/IAM instance profile not found. Attach an IAM role to EC2 or run in local demo mode.",
                503,
            )
        if isinstance(exc, ClientError):
            code = exc.response.get("Error", {}).get("Code", "AWSClientError")
            if code in ("AccessDeniedException", "AccessDenied", "UnauthorizedOperation"):
                return StoreError(
                    f"IAM permission denied during {action}. Verify aws/iam-policy.json is attached to the EC2 instance role.",
                    403,
                )
            if code == "ResourceNotFoundException":
                return StoreError(
                    f"DynamoDB table missing during {action}. Run aws/create-dynamodb-tables.sh first.",
                    503,
                )
            return StoreError(f"AWS DynamoDB error during {action}: {code}", 502)
        return StoreError(f"AWS service error during {action}.", 502)

    # Users
    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        try:
            resp = self.tables["users"].get_item(Key={"user_id": user_id})
            item = resp.get("Item")
            return to_native(item) if item else None
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("get_user_by_id", exc)

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        try:
            resp = self.tables["users"].query(
                IndexName="email-index",
                KeyConditionExpression=Key("email").eq(email.strip().lower()),
                Limit=1,
            )
            items = resp.get("Items", [])
            return to_native(items[0]) if items else None
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("get_user_by_email", exc)

    def create_user(self, user: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["users"].put_item(Item=to_dynamodb(user))
            return copy.deepcopy(user)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("create_user", exc)

    # Jewelry
    def list_jewelry(self) -> list[dict[str, Any]]:
        try:
            items: list[dict[str, Any]] = []
            resp = self.tables["jewelry"].scan()
            items.extend(resp.get("Items", []))
            while "LastEvaluatedKey" in resp:
                resp = self.tables["jewelry"].scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
                items.extend(resp.get("Items", []))
            return to_native(items)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_jewelry", exc)

    def get_jewelry(self, item_id: str) -> dict[str, Any] | None:
        try:
            resp = self.tables["jewelry"].get_item(Key={"item_id": item_id})
            return to_native(resp["Item"]) if "Item" in resp else None
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("get_jewelry", exc)

    def put_jewelry(self, item: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["jewelry"].put_item(Item=to_dynamodb(item))
            return copy.deepcopy(item)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_jewelry", exc)

    def delete_jewelry(self, item_id: str) -> bool:
        try:
            resp = self.tables["jewelry"].delete_item(Key={"item_id": item_id}, ReturnValues="ALL_OLD")
            return bool(resp.get("Attributes"))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("delete_jewelry", exc)

    # Wishlists
    def list_wishlist(self, owner_id: str) -> list[dict[str, Any]]:
        try:
            resp = self.tables["wishlists"].query(KeyConditionExpression=Key("owner_id").eq(owner_id))
            return to_native(resp.get("Items", []))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_wishlist", exc)

    def put_wishlist_item(self, entry: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["wishlists"].put_item(Item=to_dynamodb(entry))
            return copy.deepcopy(entry)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_wishlist_item", exc)

    def delete_wishlist_item(self, owner_id: str, item_id: str) -> bool:
        try:
            resp = self.tables["wishlists"].delete_item(
                Key={"owner_id": owner_id, "item_id": item_id}, ReturnValues="ALL_OLD"
            )
            return bool(resp.get("Attributes"))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("delete_wishlist_item", exc)

    # Carts
    def list_cart(self, owner_id: str) -> list[dict[str, Any]]:
        try:
            resp = self.tables["carts"].query(KeyConditionExpression=Key("owner_id").eq(owner_id))
            return to_native(resp.get("Items", []))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_cart", exc)

    def put_cart_item(self, entry: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["carts"].put_item(Item=to_dynamodb(entry))
            return copy.deepcopy(entry)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_cart_item", exc)

    def delete_cart_item(self, owner_id: str, item_id: str) -> bool:
        try:
            resp = self.tables["carts"].delete_item(
                Key={"owner_id": owner_id, "item_id": item_id}, ReturnValues="ALL_OLD"
            )
            return bool(resp.get("Attributes"))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("delete_cart_item", exc)

    def clear_cart(self, owner_id: str) -> None:
        try:
            items = self.list_cart(owner_id)
            if not items:
                return
            with self.tables["carts"].batch_writer() as batch:
                for it in items:
                    batch.delete_item(Key={"owner_id": owner_id, "item_id": it["item_id"]})
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("clear_cart", exc)

    # Coupons
    def get_coupon(self, code: str) -> dict[str, Any] | None:
        try:
            resp = self.tables["coupons"].get_item(Key={"coupon_code": code.strip().upper()})
            return to_native(resp["Item"]) if "Item" in resp else None
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("get_coupon", exc)

    def list_coupons(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        try:
            resp = self.tables["coupons"].scan()
            items = to_native(resp.get("Items", []))
            if owner_id is None:
                return items
            return [c for c in items if c.get("owner_id") in (owner_id, "PUBLIC")]
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_coupons", exc)

    def put_coupon(self, coupon: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["coupons"].put_item(Item=to_dynamodb(coupon))
            return copy.deepcopy(coupon)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_coupon", exc)

    def delete_coupon(self, code: str) -> bool:
        try:
            resp = self.tables["coupons"].delete_item(
                Key={"coupon_code": code.strip().upper()}, ReturnValues="ALL_OLD"
            )
            return bool(resp.get("Attributes"))
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("delete_coupon", exc)

    # Orders
    def put_order(self, order: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["orders"].put_item(Item=to_dynamodb(order))
            return copy.deepcopy(order)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_order", exc)

    def list_orders(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        try:
            if owner_id is not None:
                resp = self.tables["orders"].query(KeyConditionExpression=Key("owner_id").eq(owner_id))
            else:
                resp = self.tables["orders"].scan()
            items = to_native(resp.get("Items", []))
            return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_orders", exc)

    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None:
        try:
            resp = self.tables["orders"].query(
                IndexName="order_id-index",
                KeyConditionExpression=Key("order_id").eq(order_id),
                Limit=1,
            )
            items = resp.get("Items", [])
            return to_native(items[0]) if items else None
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("get_order_by_id", exc)

    # Quiz Attempts
    def put_quiz_attempt(self, attempt: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["quiz"].put_item(Item=to_dynamodb(attempt))
            return copy.deepcopy(attempt)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_quiz_attempt", exc)

    def list_quiz_attempts(self, owner_id: str) -> list[dict[str, Any]]:
        try:
            resp = self.tables["quiz"].query(KeyConditionExpression=Key("owner_id").eq(owner_id))
            return sorted(to_native(resp.get("Items", [])), key=lambda x: x.get("created_at", ""), reverse=True)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_quiz_attempts", exc)

    # Notifications
    def put_notification(self, notification: dict[str, Any]) -> dict[str, Any]:
        try:
            self.tables["notifications"].put_item(Item=to_dynamodb(notification))
            return copy.deepcopy(notification)
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("put_notification", exc)

    def list_notifications(self, recipient: str | None = None, owner_id: str | None = None) -> list[dict[str, Any]]:
        try:
            resp = self.tables["notifications"].scan()
            items = to_native(resp.get("Items", []))
            if recipient or owner_id:
                items = [
                    n
                    for n in items
                    if (recipient and n.get("recipient", "").lower() == recipient.lower())
                    or (owner_id and (n.get("metadata") or {}).get("owner_id") == owner_id)
                ]
            return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)[:100]
        except (ClientError, BotoCoreError) as exc:
            raise self._handle_aws_error("list_notifications", exc)

    def reassign_guest_data(self, guest_id: str, user_id: str) -> None:
        if not guest_id or guest_id == user_id:
            return
        try:
            for w in self.list_wishlist(guest_id):
                self.put_wishlist_item({**w, "owner_id": user_id})
                self.delete_wishlist_item(guest_id, w["item_id"])
            user_cart = {c["item_id"]: c for c in self.list_cart(user_id)}
            for c in self.list_cart(guest_id):
                if c["item_id"] in user_cart:
                    merged_qty = int(user_cart[c["item_id"]]["quantity"]) + int(c["quantity"])
                    item = self.get_jewelry(c["item_id"])
                    if item:
                        merged_qty = min(merged_qty, max(1, int(item.get("stock", 1))))
                    self.put_cart_item({**user_cart[c["item_id"]], "quantity": merged_qty})
                else:
                    self.put_cart_item({**c, "owner_id": user_id})
                self.delete_cart_item(guest_id, c["item_id"])
            for cpn in self.list_coupons(guest_id):
                if cpn.get("owner_id") == guest_id:
                    self.put_coupon({**cpn, "owner_id": user_id})
            for att in self.list_quiz_attempts(guest_id):
                self.put_quiz_attempt({**att, "owner_id": user_id})
            for ord_item in self.list_orders(guest_id):
                self.put_order({**ord_item, "owner_id": user_id})
                self.tables["orders"].delete_item(Key={"owner_id": guest_id, "order_id": ord_item["order_id"]})
        except (ClientError, BotoCoreError) as exc:
            app.logger.warning("Guest data merge warning: %s", exc)


# ---------------------------------------------------------------------------
# Notification Service (Amazon SNS in AWS Mode, Local Simulation otherwise)
# ---------------------------------------------------------------------------
class NotificationService:
    def __init__(self, store: LocalJSONStore | AWSDynamoDBStore, topic_arn: str, region: str):
        self.store = store
        self.topic_arn = topic_arn
        self.region = region
        self._sns = None
        if store.mode == "aws" and topic_arn:
            cfg = BotoConfig(region_name=region, connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})
            self._sns = boto3.client("sns", region_name=region, config=cfg)

    def send(
        self,
        event_type: str,
        subject: str,
        message: str,
        recipient: str = "store-ops@svarnaheritage.in",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ntf_id = f"NTF-{uuid.uuid4().hex[:8].upper()}"
        now = utc_now_iso()
        meta = metadata or {}

        channel = "LOCAL_SIMULATION"
        status = "SIMULATED"
        sns_message_id = f"local-sim-{uuid.uuid4().hex[:10]}"

        if self._sns is not None and self.topic_arn:
            try:
                resp = self._sns.publish(
                    TopicArn=self.topic_arn,
                    Subject=subject[:100],
                    Message=message,
                    MessageAttributes={
                        "EventType": {"DataType": "String", "StringValue": event_type},
                        "Recipient": {"DataType": "String", "StringValue": recipient},
                    },
                )
                channel = "SNS"
                status = "PUBLISHED"
                sns_message_id = resp.get("MessageId", "")
            except (ClientError, BotoCoreError) as exc:
                channel = "SNS"
                status = "FAILED"
                sns_message_id = f"error:{type(exc).__name__}"
                app.logger.error("SNS publish failed for %s: %s", event_type, exc)
        else:
            app.logger.info("[SNS LOCAL SIMULATION] %s | To: %s | %s — %s", event_type, recipient, subject, message)

        record = {
            "notification_id": ntf_id,
            "event_type": event_type,
            "recipient": recipient,
            "subject": subject,
            "message": message,
            "channel": channel,
            "status": status,
            "sns_message_id": sns_message_id,
            "metadata": meta,
            "created_at": now,
        }
        try:
            self.store.put_notification(record)
        except StoreError as exc:
            app.logger.error("Failed persisting notification log: %s", exc.message)
        return record


# ---------------------------------------------------------------------------
# Backend Mode Initialization (Clean Separation: AWS vs Local Demo Mode)
# ---------------------------------------------------------------------------
def initialize_services() -> tuple[LocalJSONStore | AWSDynamoDBStore, NotificationService, str]:
    should_try_aws = APP_MODE_ENV == "aws" or (
        APP_MODE_ENV == "auto"
        and bool(
            os.environ.get("AWS_EXECUTION_ENV")
            or os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
            or os.environ.get("USE_AWS", "").lower() == "true"
        )
    )

    if should_try_aws:
        try:
            aws_store = AWSDynamoDBStore(AWS_REGION, TABLE_NAMES)
            aws_store.verify_connectivity()
            aws_store.seed_if_empty()
            notifier = NotificationService(aws_store, SNS_TOPIC_ARN, AWS_REGION)
            reason = f"Connected to Amazon DynamoDB ({AWS_REGION})"
            return aws_store, notifier, reason
        except Exception as exc:
            if APP_MODE_ENV == "aws":
                app.logger.error("APP_MODE=aws requested, DynamoDB check failed: %s", exc)
                aws_store = AWSDynamoDBStore(AWS_REGION, TABLE_NAMES)
                notifier = NotificationService(aws_store, SNS_TOPIC_ARN, AWS_REGION)
                return aws_store, notifier, f"AWS mode configured (pending IAM/table setup: {exc})"
            app.logger.info("AWS unavailable in auto mode (%s); activating Local Demo Mode.", exc)

    local_store = LocalJSONStore(LOCAL_DB_PATH)
    notifier = NotificationService(local_store, "", AWS_REGION)
    return local_store, notifier, "Persistent Local Demo Mode (instance/demo_data.json)"


store, notifier, MODE_STATUS_NOTE = initialize_services()


# ---------------------------------------------------------------------------
# Identity, Session & Auth Decorators
# ---------------------------------------------------------------------------
def get_or_create_guest_id() -> str:
    gid = session.get("guest_id")
    if not gid:
        gid = f"guest-{uuid.uuid4().hex[:12]}"
        session["guest_id"] = gid
    return gid


def get_current_user() -> dict[str, Any] | None:
    uid = session.get("user_id")
    if not uid:
        return None
    try:
        user = store.get_user_by_id(uid)
        if not user:
            session.pop("user_id", None)
            return None
        return sanitize_user(user)
    except StoreError:
        return None


def sanitize_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": user["user_id"],
        "name": user["name"],
        "email": user["email"],
        "role": user.get("role", "customer"),
        "phone": user.get("phone", ""),
        "created_at": user.get("created_at", ""),
    }


def get_owner_id() -> str:
    uid = session.get("user_id")
    if uid:
        return uid
    return get_or_create_guest_id()


def login_required_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Please sign in to continue."}), 401
        return fn(*args, **kwargs)

    return wrapper


def admin_required_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Admin authentication required."}), 401
        if user.get("role") != "admin":
            return jsonify({"error": "Shop owner (admin) access required."}), 403
        return fn(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Pricing, Coupon & Cart Calculation Logic
# ---------------------------------------------------------------------------
def evaluate_coupon(code: str, subtotal: int, owner_id: str) -> tuple[dict[str, Any] | None, int, str | None]:
    code_u = code.strip().upper()
    if not code_u:
        return None, 0, "Please enter a coupon code."

    coupon = store.get_coupon(code_u)
    if not coupon:
        return None, 0, f"Coupon '{code_u}' was not found."

    if coupon.get("owner_id") not in ("PUBLIC", owner_id):
        return None, 0, "This coupon belongs to a different customer account."

    if coupon.get("used") and coupon.get("source") != "promo":
        return None, 0, f"Coupon '{code_u}' has already been redeemed."

    expires = coupon.get("expires_at", "")
    if expires:
        try:
            exp_date = dt.date.fromisoformat(expires[:10])
            if dt.datetime.now(dt.timezone.utc).date() > exp_date:
                return None, 0, f"Coupon '{code_u}' expired on {expires}."
        except ValueError:
            pass

    min_order = int(coupon.get("min_order_inr", 0))
    if subtotal < min_order:
        return None, 0, f"Minimum order value for '{code_u}' is {format_inr(min_order)}."

    pct = float(coupon.get("discount_percent", 0))
    raw_discount = int(round(subtotal * pct / 100.0))
    max_disc = int(coupon.get("max_discount_inr", 0))
    discount = min(raw_discount, max_disc) if max_disc > 0 else raw_discount
    discount = min(discount, subtotal)
    return coupon, discount, None


def build_cart_summary(owner_id: str) -> dict[str, Any]:
    raw_cart = store.list_cart(owner_id)
    all_jewelry = {j["item_id"]: j for j in store.list_jewelry()}

    items = []
    subtotal = 0
    total_qty = 0
    for entry in raw_cart:
        jewel = all_jewelry.get(entry["item_id"])
        if not jewel:
            continue
        qty = max(1, int(entry.get("quantity", 1)))
        stock = max(0, int(jewel.get("stock", 0)))
        price = int(jewel["price_inr"])
        line_total = price * qty
        subtotal += line_total
        total_qty += qty
        items.append(
            {
                "item_id": jewel["item_id"],
                "name": jewel["name"],
                "category": jewel["category"],
                "tradition": jewel["tradition"],
                "purity": jewel["purity"],
                "weight_grams": jewel["weight_grams"],
                "price_inr": price,
                "stock": stock,
                "quantity": qty,
                "line_total_inr": line_total,
                "image_url": jewel["image_url"],
                "in_stock": stock >= qty and stock > 0,
            }
        )

    applied_code = session.get("applied_coupon", "").strip().upper()
    applied_coupon = None
    discount = 0
    coupon_warning = None
    if applied_code and subtotal > 0:
        coupon, discount, err = evaluate_coupon(applied_code, subtotal, owner_id)
        if err:
            coupon_warning = err
            session.pop("applied_coupon", None)
            applied_code = ""
        else:
            applied_coupon = coupon
    elif applied_code and subtotal == 0:
        session.pop("applied_coupon", None)
        applied_code = ""

    taxable = max(0, subtotal - discount)
    gst = int(round(taxable * GST_RATE)) if subtotal > 0 else 0
    shipping = 0 if (subtotal == 0 or taxable >= FREE_SHIPPING_THRESHOLD) else STANDARD_SHIPPING_FEE
    total = taxable + gst + shipping

    return {
        "items": items,
        "item_count": total_qty,
        "subtotal_inr": subtotal,
        "coupon_code": applied_code,
        "coupon": applied_coupon,
        "coupon_warning": coupon_warning,
        "discount_inr": discount,
        "gst_rate_percent": int(GST_RATE * 100),
        "gst_inr": gst,
        "shipping_inr": shipping,
        "free_shipping_threshold_inr": FREE_SHIPPING_THRESHOLD,
        "total_inr": total,
    }


def build_nav_counts() -> tuple[int, int]:
    try:
        oid = get_owner_id()
        wish_count = len(store.list_wishlist(oid))
        cart_count = sum(max(1, int(c.get("quantity", 1))) for c in store.list_cart(oid))
        return wish_count, cart_count
    except StoreError:
        return 0, 0


@app.context_processor
def inject_globals():
    user = get_current_user()
    wish_count, cart_count = build_nav_counts()
    return {
        "current_user": user,
        "wish_count": wish_count,
        "cart_count": cart_count,
        "app_mode": store.mode,
        "mode_note": MODE_STATUS_NOTE,
        "aws_region": AWS_REGION,
        "sns_configured": bool(SNS_TOPIC_ARN and store.mode == "aws"),
        "categories": CATEGORIES,
        "traditions": TRADITIONS,
        "occasions": OCCASIONS,
        "order_statuses": ORDER_STATUSES,
    }


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------
@app.errorhandler(StoreError)
def handle_store_error(err: StoreError):
    if request.path.startswith("/api/"):
        return jsonify({"error": err.message, "mode": store.mode}), err.status_code
    return render_template("index.html", error_message=err.message, featured_items=[]), err.status_code


@app.errorhandler(404)
def handle_404(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Requested resource not found."}), 404
    return redirect(url_for("home"))


# ---------------------------------------------------------------------------
# Frontend Page Routes
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    jewelry = store.list_jewelry()
    featured = [j for j in jewelry if j.get("featured")][:6]
    owner_id = get_owner_id()
    wished_ids = {w["item_id"] for w in store.list_wishlist(owner_id)}
    return render_template("index.html", featured_items=featured, all_items=jewelry, wished_ids=wished_ids)


@app.route("/catalog")
def catalog():
    return render_template("catalog.html")


@app.route("/jewelry/<item_id>")
def jewelry_detail(item_id: str):
    item = store.get_jewelry(item_id)
    if not item:
        return redirect(url_for("catalog"))
    owner_id = get_owner_id()
    wished_ids = {w["item_id"] for w in store.list_wishlist(owner_id)}
    all_items = store.list_jewelry()
    related = [
        j for j in all_items if j["item_id"] != item_id and (j["category"] == item["category"] or j["tradition"] == item["tradition"])
    ][:4]
    return render_template("jewelry_detail.html", item=item, related_items=related, is_wished=(item_id in wished_ids))


@app.route("/wishlist")
def wishlist_page():
    return render_template("wishlist.html")


@app.route("/cart")
def cart_page():
    return render_template("cart.html")


@app.route("/checkout")
def checkout_page():
    summary = build_cart_summary(get_owner_id())
    if not summary["items"]:
        return redirect(url_for("cart_page"))
    return render_template("checkout.html", summary=summary)


@app.route("/order/<order_id>")
def order_confirmation_page(order_id: str):
    order = store.get_order_by_id(order_id)
    if not order:
        return redirect(url_for("home"))
    user = get_current_user()
    owner_id = get_owner_id()
    is_admin = bool(user and user.get("role") == "admin")
    if order["owner_id"] != owner_id and not is_admin:
        return redirect(url_for("account_page"))
    ntfs = [
        n
        for n in store.list_notifications()
        if (n.get("metadata") or {}).get("order_id") == order_id
    ]
    return render_template("order_confirmation.html", order=order, order_notifications=ntfs)


@app.route("/quiz")
def quiz_page():
    return render_template("quiz.html")


@app.route("/account")
def account_page():
    return render_template("account.html")


@app.route("/admin")
def admin_page():
    return render_template("admin.html")


# ---------------------------------------------------------------------------
# Health & System Status API
# ---------------------------------------------------------------------------
@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify(
        {
            "status": "ok",
            "app": "Svarna Heritage — South Indian Wedding Jewelry Online",
            "mode": store.mode,
            "mode_note": MODE_STATUS_NOTE,
            "aws_region": AWS_REGION,
            "sns_topic_configured": bool(SNS_TOPIC_ARN),
            "tables": TABLE_NAMES,
            "timestamp": utc_now_iso(),
        }
    )


# ---------------------------------------------------------------------------
# Authentication APIs
# ---------------------------------------------------------------------------
@app.route("/api/auth/me", methods=["GET"])
def api_auth_me():
    user = get_current_user()
    wish_count, cart_count = build_nav_counts()
    return jsonify(
        {
            "authenticated": bool(user),
            "user": user,
            "owner_id": get_owner_id(),
            "wish_count": wish_count,
            "cart_count": cart_count,
        }
    )


@app.route("/api/auth/register", methods=["POST"])
def api_auth_register():
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    phone = (payload.get("phone") or "").strip()

    if len(name) < 2:
        return jsonify({"error": "Please enter your full name (at least 2 characters)."}), 400
    if not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters long."}), 400

    if store.get_user_by_email(email):
        return jsonify({"error": "An account with this email already exists."}), 409

    guest_id = session.get("guest_id")
    user_id = f"user-{uuid.uuid4().hex[:10]}"
    user = {
        "user_id": user_id,
        "name": name,
        "email": email,
        "password_hash": generate_password_hash(password),
        "role": "customer",
        "phone": phone,
        "created_at": utc_now_iso(),
    }
    store.create_user(user)

    if guest_id:
        store.reassign_guest_data(guest_id, user_id)

    session["user_id"] = user_id

    notifier.send(
        event_type="WELCOME_CUSTOMER",
        recipient=email,
        subject="Welcome to Svarna Heritage Bridal Atelier",
        message=f"Vanakkam {name}! Your bridal account is ready. Use code BRIDALWELCOME for 10% off orders above ₹25,000.",
        metadata={"owner_id": user_id},
    )

    wish_count, cart_count = build_nav_counts()
    return (
        jsonify(
            {
                "message": "Account created successfully.",
                "user": sanitize_user(user),
                "wish_count": wish_count,
                "cart_count": cart_count,
            }
        ),
        201,
    )


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    user = store.get_user_by_email(email)
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Invalid email or password."}), 401

    guest_id = session.get("guest_id")
    if guest_id and guest_id != user["user_id"]:
        store.reassign_guest_data(guest_id, user["user_id"])

    session["user_id"] = user["user_id"]
    wish_count, cart_count = build_nav_counts()
    return jsonify(
        {
            "message": f"Welcome back, {user['name']}.",
            "user": sanitize_user(user),
            "wish_count": wish_count,
            "cart_count": cart_count,
        }
    )


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.pop("user_id", None)
    session.pop("applied_coupon", None)
    return jsonify({"message": "You have been signed out."})


# ---------------------------------------------------------------------------
# Jewelry Catalog APIs (CRUD)
# ---------------------------------------------------------------------------
@app.route("/api/jewelry", methods=["GET"])
def api_list_jewelry():
    items = store.list_jewelry()
    owner_id = get_owner_id()
    wished_ids = {w["item_id"] for w in store.list_wishlist(owner_id)}

    q = (request.args.get("q") or "").strip().lower()
    category = (request.args.get("category") or "").strip()
    tradition = (request.args.get("tradition") or "").strip()
    occasion = (request.args.get("occasion") or "").strip()
    featured = request.args.get("featured")
    min_price = safe_float(request.args.get("min_price"), 0)
    max_price = safe_float(request.args.get("max_price"), 0)
    sort = (request.args.get("sort") or "featured").strip()

    filtered = []
    for it in items:
        if q:
            hay = " ".join(
                str(it.get(k, ""))
                for k in ("name", "category", "tradition", "occasion", "stones", "heritage_story", "item_id")
            ).lower()
            if q not in hay:
                continue
        if category and category.lower() != "all" and it.get("category", "").lower() != category.lower():
            continue
        if tradition and tradition.lower() != "all" and it.get("tradition", "").lower() != tradition.lower():
            continue
        if occasion and occasion.lower() != "all" and it.get("occasion", "").lower() != occasion.lower():
            continue
        if featured == "true" and not it.get("featured"):
            continue
        price = float(it.get("price_inr", 0))
        if min_price > 0 and price < min_price:
            continue
        if max_price > 0 and price > max_price:
            continue
        enriched = dict(it)
        enriched["is_wished"] = it["item_id"] in wished_ids
        filtered.append(enriched)

    if sort == "price_asc":
        filtered.sort(key=lambda x: x["price_inr"])
    elif sort == "price_desc":
        filtered.sort(key=lambda x: x["price_inr"], reverse=True)
    elif sort == "weight_desc":
        filtered.sort(key=lambda x: float(x.get("weight_grams", 0)), reverse=True)
    elif sort == "newest":
        filtered.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    else:
        filtered.sort(key=lambda x: (not bool(x.get("featured")), -x["price_inr"]))

    return jsonify({"items": filtered, "total": len(filtered)})


@app.route("/api/jewelry/<item_id>", methods=["GET"])
def api_get_jewelry(item_id: str):
    item = store.get_jewelry(item_id)
    if not item:
        return jsonify({"error": "Jewelry piece not found."}), 404
    wished_ids = {w["item_id"] for w in store.list_wishlist(get_owner_id())}
    enriched = dict(item)
    enriched["is_wished"] = item_id in wished_ids
    return jsonify({"item": enriched})


@app.route("/api/jewelry", methods=["POST"])
@admin_required_api
def api_create_jewelry():
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    category = (payload.get("category") or "Temple Haram").strip()
    tradition = (payload.get("tradition") or "Tamil Nadu").strip()
    occasion = (payload.get("occasion") or "Muhurtham").strip()
    price_inr = safe_int(payload.get("price_inr"), -1)
    weight_grams = safe_float(payload.get("weight_grams"), -1)
    stock = safe_int(payload.get("stock"), -1)

    if len(name) < 3:
        return jsonify({"error": "Jewelry name must be at least 3 characters."}), 400
    if price_inr <= 0:
        return jsonify({"error": "Price in INR must be greater than zero."}), 400
    if weight_grams <= 0:
        return jsonify({"error": "Weight in grams must be greater than zero."}), 400
    if stock < 0:
        return jsonify({"error": "Stock cannot be negative."}), 400

    item_id = (payload.get("item_id") or f"SV-{uuid.uuid4().hex[:6].upper()}").strip().upper()
    if store.get_jewelry(item_id):
        return jsonify({"error": f"Jewelry ID '{item_id}' already exists."}), 409

    now = utc_now_iso()
    image_url = (payload.get("image_url") or "/static/images/lakshmi-haram.jpg").strip()
    if not (image_url.startswith("/") or image_url.startswith("https://") or image_url.startswith("http://")):
        image_url = "/static/images/lakshmi-haram.jpg"

    item = {
        "item_id": item_id,
        "name": name,
        "slug": slugify(name),
        "category": category,
        "tradition": tradition,
        "occasion": occasion,
        "metal": (payload.get("metal") or "Antique Yellow Gold").strip(),
        "purity": (payload.get("purity") or "22K (916 BIS)").strip(),
        "weight_grams": round(weight_grams, 2),
        "stones": (payload.get("stones") or "Kemp Rubies").strip(),
        "price_inr": price_inr,
        "stock": stock,
        "badge": (payload.get("badge") or "New Arrival").strip(),
        "featured": bool(payload.get("featured", False)),
        "image_url": image_url,
        "heritage_story": (payload.get("heritage_story") or "Handcrafted South Indian bridal heirloom.").strip(),
        "motif_symbolism": (payload.get("motif_symbolism") or "Traditional auspicious bridal motif.").strip(),
        "care_tips": (payload.get("care_tips") or "Store dry in a lined velvet heirloom box.").strip(),
        "created_at": now,
        "updated_at": now,
    }
    store.put_jewelry(item)
    return jsonify({"message": "Jewelry piece added to catalog.", "item": item}), 201


@app.route("/api/jewelry/<item_id>", methods=["PUT"])
@admin_required_api
def api_update_jewelry(item_id: str):
    existing = store.get_jewelry(item_id)
    if not existing:
        return jsonify({"error": "Jewelry piece not found."}), 404

    payload = request.get_json(silent=True) or {}
    updated = dict(existing)

    for field in (
        "name",
        "category",
        "tradition",
        "occasion",
        "metal",
        "purity",
        "stones",
        "badge",
        "heritage_story",
        "motif_symbolism",
        "care_tips",
    ):
        if field in payload and str(payload[field]).strip():
            updated[field] = str(payload[field]).strip()

    if "image_url" in payload and str(payload["image_url"]).strip():
        img = str(payload["image_url"]).strip()
        if img.startswith("/") or img.startswith("https://") or img.startswith("http://"):
            updated["image_url"] = img

    if "price_inr" in payload:
        p = safe_int(payload["price_inr"], -1)
        if p <= 0:
            return jsonify({"error": "Price must be a positive number."}), 400
        updated["price_inr"] = p

    if "weight_grams" in payload:
        w = safe_float(payload["weight_grams"], -1)
        if w <= 0:
            return jsonify({"error": "Weight must be greater than zero."}), 400
        updated["weight_grams"] = round(w, 2)

    if "stock" in payload:
        s = safe_int(payload["stock"], -1)
        if s < 0:
            return jsonify({"error": "Stock cannot be negative."}), 400
        updated["stock"] = s

    if "featured" in payload:
        updated["featured"] = bool(payload["featured"])

    updated["slug"] = slugify(updated["name"])
    updated["updated_at"] = utc_now_iso()
    store.put_jewelry(updated)
    return jsonify({"message": "Jewelry piece updated.", "item": updated})


@app.route("/api/jewelry/<item_id>", methods=["DELETE"])
@admin_required_api
def api_delete_jewelry(item_id: str):
    if not store.delete_jewelry(item_id):
        return jsonify({"error": "Jewelry piece not found."}), 404
    return jsonify({"message": f"Removed {item_id} from catalog."})


# ---------------------------------------------------------------------------
# Wishlist APIs
# ---------------------------------------------------------------------------
@app.route("/api/wishlist", methods=["GET"])
def api_get_wishlist():
    owner_id = get_owner_id()
    entries = store.list_wishlist(owner_id)
    catalog = {j["item_id"]: j for j in store.list_jewelry()}
    items = []
    for e in sorted(entries, key=lambda x: x.get("added_at", ""), reverse=True):
        j = catalog.get(e["item_id"])
        if not j:
            continue
        items.append(
            {
                **j,
                "added_at": e.get("added_at", ""),
                "price_alert_enabled": bool(e.get("price_alert_enabled", False)),
            }
        )
    return jsonify({"items": items, "count": len(items)})


@app.route("/api/wishlist", methods=["POST"])
def api_add_wishlist():
    payload = request.get_json(silent=True) or {}
    item_id = (payload.get("item_id") or "").strip()
    if not item_id or not store.get_jewelry(item_id):
        return jsonify({"error": "Valid jewelry item_id is required."}), 400

    owner_id = get_owner_id()
    entry = {
        "owner_id": owner_id,
        "item_id": item_id,
        "added_at": utc_now_iso(),
        "price_alert_enabled": bool(payload.get("price_alert_enabled", False)),
    }
    store.put_wishlist_item(entry)
    count = len(store.list_wishlist(owner_id))
    return jsonify({"message": "Saved to your bridal wishlist.", "entry": entry, "wish_count": count}), 201


@app.route("/api/wishlist/<item_id>", methods=["DELETE"])
def api_remove_wishlist(item_id: str):
    owner_id = get_owner_id()
    store.delete_wishlist_item(owner_id, item_id)
    count = len(store.list_wishlist(owner_id))
    return jsonify({"message": "Removed from wishlist.", "wish_count": count})


@app.route("/api/wishlist/<item_id>/alert", methods=["PUT"])
def api_toggle_wishlist_alert(item_id: str):
    owner_id = get_owner_id()
    entries = {w["item_id"]: w for w in store.list_wishlist(owner_id)}
    if item_id not in entries:
        return jsonify({"error": "Item is not in your wishlist."}), 404
    payload = request.get_json(silent=True) or {}
    enabled = bool(payload.get("enabled", not entries[item_id].get("price_alert_enabled", False)))
    updated = {**entries[item_id], "price_alert_enabled": enabled}
    store.put_wishlist_item(updated)
    return jsonify({"message": "Price/stock alert updated.", "price_alert_enabled": enabled})


@app.route("/api/wishlist/<item_id>/move-to-cart", methods=["POST"])
def api_move_wishlist_to_cart(item_id: str):
    owner_id = get_owner_id()
    item = store.get_jewelry(item_id)
    if not item:
        return jsonify({"error": "Jewelry item not found."}), 404
    if int(item.get("stock", 0)) < 1:
        return jsonify({"error": "This piece is currently out of stock."}), 409

    existing = {c["item_id"]: c for c in store.list_cart(owner_id)}.get(item_id)
    new_qty = min(int(item["stock"]), (int(existing["quantity"]) + 1) if existing else 1)
    store.put_cart_item(
        {
            "owner_id": owner_id,
            "item_id": item_id,
            "quantity": new_qty,
            "updated_at": utc_now_iso(),
        }
    )
    store.delete_wishlist_item(owner_id, item_id)
    wish_count, cart_count = build_nav_counts()
    return jsonify(
        {
            "message": f"Moved '{item['name']}' to your shopping bag.",
            "wish_count": wish_count,
            "cart_count": cart_count,
        }
    )


# ---------------------------------------------------------------------------
# Shopping Cart & Coupon APIs
# ---------------------------------------------------------------------------
@app.route("/api/cart", methods=["GET"])
def api_get_cart():
    return jsonify(build_cart_summary(get_owner_id()))


@app.route("/api/cart", methods=["POST"])
def api_add_cart():
    payload = request.get_json(silent=True) or {}
    item_id = (payload.get("item_id") or "").strip()
    add_qty = safe_int(payload.get("quantity", 1), 1)
    if add_qty < 1:
        return jsonify({"error": "Quantity must be at least 1."}), 400

    item = store.get_jewelry(item_id)
    if not item:
        return jsonify({"error": "Jewelry piece not found."}), 404
    stock = int(item.get("stock", 0))
    if stock < 1:
        return jsonify({"error": "This piece is currently out of stock."}), 409

    owner_id = get_owner_id()
    existing = {c["item_id"]: c for c in store.list_cart(owner_id)}.get(item_id)
    new_qty = (int(existing["quantity"]) + add_qty) if existing else add_qty
    if new_qty > stock:
        new_qty = stock
        msg = f"Maximum available stock ({stock}) added for {item['name']}."
    else:
        msg = f"Added '{item['name']}' to your shopping bag."

    store.put_cart_item(
        {
            "owner_id": owner_id,
            "item_id": item_id,
            "quantity": new_qty,
            "updated_at": utc_now_iso(),
        }
    )
    summary = build_cart_summary(owner_id)
    return jsonify({"message": msg, **summary}), 201


@app.route("/api/cart/<item_id>", methods=["PUT"])
def api_update_cart_item(item_id: str):
    payload = request.get_json(silent=True) or {}
    qty = safe_int(payload.get("quantity"), 0)
    owner_id = get_owner_id()

    if qty <= 0:
        store.delete_cart_item(owner_id, item_id)
        return jsonify({"message": "Item removed from bag.", **build_cart_summary(owner_id)})

    item = store.get_jewelry(item_id)
    if not item:
        return jsonify({"error": "Jewelry piece not found."}), 404
    stock = int(item.get("stock", 0))
    if qty > stock:
        return jsonify({"error": f"Only {stock} piece(s) currently available in stock."}), 409

    store.put_cart_item(
        {
            "owner_id": owner_id,
            "item_id": item_id,
            "quantity": qty,
            "updated_at": utc_now_iso(),
        }
    )
    return jsonify({"message": "Quantity updated.", **build_cart_summary(owner_id)})


@app.route("/api/cart/<item_id>", methods=["DELETE"])
def api_delete_cart_item(item_id: str):
    owner_id = get_owner_id()
    store.delete_cart_item(owner_id, item_id)
    return jsonify({"message": "Removed item from shopping bag.", **build_cart_summary(owner_id)})


@app.route("/api/cart/coupon/apply", methods=["POST"])
def api_apply_coupon():
    payload = request.get_json(silent=True) or {}
    code = (payload.get("coupon_code") or "").strip().upper()
    owner_id = get_owner_id()
    summary = build_cart_summary(owner_id)
    if summary["subtotal_inr"] <= 0:
        return jsonify({"error": "Add jewelry pieces to your bag before applying a coupon."}), 400

    coupon, discount, err = evaluate_coupon(code, summary["subtotal_inr"], owner_id)
    if err:
        return jsonify({"error": err}), 400

    session["applied_coupon"] = coupon["coupon_code"]
    updated = build_cart_summary(owner_id)
    return jsonify(
        {
            "message": f"Coupon {coupon['coupon_code']} applied! You saved {format_inr(discount)}.",
            **updated,
        }
    )


@app.route("/api/cart/coupon", methods=["DELETE"])
def api_remove_coupon():
    session.pop("applied_coupon", None)
    return jsonify({"message": "Coupon removed.", **build_cart_summary(get_owner_id())})


# ---------------------------------------------------------------------------
# Heritage Quiz & Coupons APIs
# ---------------------------------------------------------------------------
@app.route("/api/quiz/questions", methods=["GET"])
def api_quiz_questions():
    selected = random.sample(QUIZ_BANK, k=min(5, len(QUIZ_BANK)))
    safe_questions = [
        {
            "id": q["id"],
            "question": q["question"],
            "options": q["options"],
            "tradition": q["tradition"],
        }
        for q in selected
    ]
    return jsonify({"questions": safe_questions, "total": len(safe_questions)})


@app.route("/api/quiz/submit", methods=["POST"])
def api_quiz_submit():
    payload = request.get_json(silent=True) or {}
    answers = payload.get("answers")
    if not isinstance(answers, dict) or not answers:
        return jsonify({"error": "Please answer the quiz questions before submitting."}), 400

    bank_map = {q["id"]: q for q in QUIZ_BANK}
    results = []
    score = 0
    valid_count = 0

    for qid, chosen in answers.items():
        q = bank_map.get(qid)
        if not q:
            continue
        valid_count += 1
        chosen_idx = safe_int(chosen, -1)
        correct = chosen_idx == q["answer"]
        if correct:
            score += 1
        results.append(
            {
                "id": qid,
                "question": q["question"],
                "chosen_index": chosen_idx,
                "correct_index": q["answer"],
                "correct": correct,
                "correct_answer": q["options"][q["answer"]],
                "explanation": q["explanation"],
            }
        )

    if valid_count == 0:
        return jsonify({"error": "No valid quiz questions found in submission."}), 400

    # Reward tiers (server-determined)
    if score >= 5:
        prefix, pct, min_ord, max_disc = "HERITAGE20", 20, 15000, 15000
        tier_label = "Master Connoisseur"
    elif score == 4:
        prefix, pct, min_ord, max_disc = "HERITAGE15", 15, 10000, 10000
        tier_label = "Bridal Scholar"
    elif score == 3:
        prefix, pct, min_ord, max_disc = "HERITAGE10", 10, 5000, 5000
        tier_label = "Tradition Admirer"
    else:
        prefix, pct, min_ord, max_disc = "WELCOME5", 5, 5000, 3000
        tier_label = "Heritage Explorer"

    owner_id = get_owner_id()
    user = get_current_user()
    suffix = secrets.token_hex(2).upper()
    code = f"{prefix}-{suffix}"
    now = utc_now_iso()
    expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).date().isoformat()

    coupon = {
        "coupon_code": code,
        "owner_id": owner_id,
        "discount_percent": pct,
        "min_order_inr": min_ord,
        "max_discount_inr": max_disc,
        "source": "quiz",
        "used": False,
        "used_order_id": "",
        "expires_at": expires,
        "description": f"Heritage Quiz reward ({tier_label} — {score}/{valid_count}): {pct}% off up to {format_inr(max_disc)}.",
        "created_at": now,
    }
    store.put_coupon(coupon)

    attempt = {
        "owner_id": owner_id,
        "attempt_id": f"QZ-{uuid.uuid4().hex[:8].upper()}",
        "score": score,
        "total_questions": valid_count,
        "tier": tier_label,
        "coupon_code": code,
        "answers": results,
        "created_at": now,
    }
    store.put_quiz_attempt(attempt)

    recipient = user["email"] if user else "guest-session@svarnaheritage.in"
    ntf = notifier.send(
        event_type="COUPON_EARNED",
        recipient=recipient,
        subject=f"You Earned a {pct}% Svarna Heritage Quiz Coupon!",
        message=(
            f"Congratulations! You scored {score}/{valid_count} ({tier_label}) on the South Indian Bridal Heritage Quiz. "
            f"Your exclusive coupon code is {code} — valid for {pct}% off (up to {format_inr(max_disc)}) until {expires}."
        ),
        metadata={"owner_id": owner_id, "coupon_code": code, "score": score},
    )

    return jsonify(
        {
            "score": score,
            "total": valid_count,
            "tier": tier_label,
            "coupon": coupon,
            "results": results,
            "notification": ntf,
        }
    )


@app.route("/api/coupons", methods=["GET"])
def api_list_coupons():
    user = get_current_user()
    if user and user.get("role") == "admin" and request.args.get("scope") == "all":
        coupons = store.list_coupons(owner_id=None)
    else:
        coupons = store.list_coupons(owner_id=get_owner_id())
    coupons.sort(key=lambda c: c.get("created_at", ""), reverse=True)
    return jsonify({"coupons": coupons})


@app.route("/api/coupons", methods=["POST"])
@admin_required_api
def api_create_coupon():
    payload = request.get_json(silent=True) or {}
    code = re.sub(r"[^A-Z0-9-]", "", (payload.get("coupon_code") or "").strip().upper())
    pct = safe_int(payload.get("discount_percent"), 0)
    min_ord = safe_int(payload.get("min_order_inr"), 0)
    max_disc = safe_int(payload.get("max_discount_inr"), 0)
    expires = (payload.get("expires_at") or "").strip()

    if len(code) < 4:
        return jsonify({"error": "Coupon code must be at least 4 alphanumeric characters."}), 400
    if pct < 1 or pct > 50:
        return jsonify({"error": "Discount percentage must be between 1% and 50%."}), 400
    if store.get_coupon(code):
        return jsonify({"error": f"Coupon code '{code}' already exists."}), 409

    if not expires:
        expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=60)).date().isoformat()

    coupon = {
        "coupon_code": code,
        "owner_id": "PUBLIC",
        "discount_percent": pct,
        "min_order_inr": max(0, min_ord),
        "max_discount_inr": max(0, max_disc),
        "source": "promo",
        "used": False,
        "used_order_id": "",
        "expires_at": expires,
        "description": (payload.get("description") or f"Store promo: {pct}% off orders above {format_inr(min_ord)}.").strip(),
        "created_at": utc_now_iso(),
    }
    store.put_coupon(coupon)
    return jsonify({"message": f"Promo coupon '{code}' created.", "coupon": coupon}), 201


@app.route("/api/coupons/<code>", methods=["DELETE"])
@admin_required_api
def api_delete_coupon(code: str):
    if not store.delete_coupon(code):
        return jsonify({"error": "Coupon not found."}), 404
    return jsonify({"message": f"Coupon '{code.upper()}' deleted."})


# ---------------------------------------------------------------------------
# Orders & Checkout APIs
# ---------------------------------------------------------------------------
@app.route("/api/orders", methods=["GET"])
def api_list_orders():
    user = get_current_user()
    if user and user.get("role") == "admin" and request.args.get("scope") == "all":
        orders = store.list_orders(owner_id=None)
    else:
        orders = store.list_orders(owner_id=get_owner_id())
    return jsonify({"orders": orders})


@app.route("/api/orders/<order_id>", methods=["GET"])
def api_get_order(order_id: str):
    order = store.get_order_by_id(order_id)
    if not order:
        return jsonify({"error": "Order not found."}), 404
    user = get_current_user()
    if order["owner_id"] != get_owner_id() and not (user and user.get("role") == "admin"):
        return jsonify({"error": "Forbidden"}), 403
    return jsonify({"order": order})


@app.route("/api/orders", methods=["POST"])
def api_create_order():
    owner_id = get_owner_id()
    summary = build_cart_summary(owner_id)
    if not summary["items"]:
        return jsonify({"error": "Your shopping bag is empty."}), 400

    payload = request.get_json(silent=True) or {}
    customer_name = (payload.get("customer_name") or "").strip()
    customer_email = (payload.get("customer_email") or "").strip().lower()
    customer_phone = (payload.get("customer_phone") or "").strip()
    shipping_address = (payload.get("shipping_address") or "").strip()
    payment_method = (payload.get("payment_method") or "UPI").strip()
    ceremony_date = (payload.get("ceremony_date") or "").strip()
    gift_note = (payload.get("gift_note") or "").strip()

    if len(customer_name) < 2:
        return jsonify({"error": "Please enter the recipient's full name."}), 400
    if not is_valid_email(customer_email):
        return jsonify({"error": "Please enter a valid email address for order confirmation."}), 400
    if len(customer_phone) < 8:
        return jsonify({"error": "Please enter a valid contact phone number."}), 400
    if len(shipping_address) < 10:
        return jsonify({"error": "Please enter a complete delivery address."}), 400

    allowed_payments = {"UPI", "Credit / Debit Card", "NetBanking", "Showroom Pickup (Pay in Store)"}
    if payment_method not in allowed_payments:
        payment_method = "UPI"

    # Re-verify stock levels strictly before placing order
    order_items = []
    for line in summary["items"]:
        live_item = store.get_jewelry(line["item_id"])
        if not live_item:
            return jsonify({"error": f"'{line['name']}' is no longer available."}), 409
        if int(live_item.get("stock", 0)) < line["quantity"]:
            return jsonify(
                {"error": f"Insufficient stock for '{live_item['name']}'. Only {live_item['stock']} available."}
            ), 409
        order_items.append(
            {
                "item_id": live_item["item_id"],
                "name": live_item["name"],
                "price_inr": int(live_item["price_inr"]),
                "quantity": line["quantity"],
                "line_total_inr": int(live_item["price_inr"]) * line["quantity"],
                "image_url": live_item["image_url"],
                "purity": live_item["purity"],
            }
        )

    order_id = f"ORD-SV-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
    now = utc_now_iso()

    order = {
        "owner_id": owner_id,
        "order_id": order_id,
        "customer_name": customer_name,
        "customer_email": customer_email,
        "customer_phone": customer_phone,
        "shipping_address": shipping_address,
        "ceremony_date": ceremony_date,
        "gift_note": gift_note,
        "payment_method": payment_method,
        "items": order_items,
        "subtotal_inr": summary["subtotal_inr"],
        "coupon_code": summary["coupon_code"],
        "discount_inr": summary["discount_inr"],
        "gst_inr": summary["gst_inr"],
        "shipping_inr": summary["shipping_inr"],
        "total_inr": summary["total_inr"],
        "status": "Placed",
        "created_at": now,
        "updated_at": now,
    }

    # Decrement inventory & emit low-stock SNS alerts
    low_stock_alerts = []
    for line in order_items:
        live_item = store.get_jewelry(line["item_id"])
        if live_item:
            new_stock = max(0, int(live_item["stock"]) - line["quantity"])
            live_item["stock"] = new_stock
            live_item["updated_at"] = now
            store.put_jewelry(live_item)
            if new_stock <= LOW_STOCK_THRESHOLD:
                low_stock_alerts.append(f"{live_item['item_id']} ({live_item['name']}: {new_stock} left)")

    # Mark single-use quiz coupon redeemed
    if summary["coupon_code"]:
        cpn = store.get_coupon(summary["coupon_code"])
        if cpn and cpn.get("source") != "promo":
            cpn["used"] = True
            cpn["used_order_id"] = order_id
            store.put_coupon(cpn)

    store.put_order(order)
    store.clear_cart(owner_id)
    session.pop("applied_coupon", None)

    savings_text = f" with coupon {order['coupon_code']} (saved {format_inr(order['discount_inr'])})" if order["coupon_code"] else ""
    ntf = notifier.send(
        event_type="ORDER_PLACED",
        recipient=customer_email,
        subject=f"Svarna Heritage Order Confirmed — {order_id}",
        message=(
            f"Dear {customer_name}, thank you for choosing Svarna Heritage! "
            f"Your bridal order {order_id} totaling {format_inr(order['total_inr'])}{savings_text} "
            f"has been placed via {payment_method}. Insured dispatch updates will follow."
        ),
        metadata={"owner_id": owner_id, "order_id": order_id, "total_inr": order["total_inr"]},
    )

    if low_stock_alerts:
        notifier.send(
            event_type="LOW_STOCK_ALERT",
            recipient="store-ops@svarnaheritage.in",
            subject=f"Low Stock Alert after {order_id}",
            message="The following bridal pieces reached low inventory: " + "; ".join(low_stock_alerts),
            metadata={"order_id": order_id},
        )

    return (
        jsonify(
            {
                "message": f"Order {order_id} placed successfully!",
                "order": order,
                "notification": ntf,
                "redirect_url": url_for("order_confirmation_page", order_id=order_id),
            }
        ),
        201,
    )


@app.route("/api/orders/<order_id>/status", methods=["PUT"])
@admin_required_api
def api_update_order_status(order_id: str):
    order = store.get_order_by_id(order_id)
    if not order:
        return jsonify({"error": "Order not found."}), 404
    payload = request.get_json(silent=True) or {}
    new_status = (payload.get("status") or "").strip()
    if new_status not in ORDER_STATUSES:
        return jsonify({"error": f"Invalid status. Allowed: {', '.join(ORDER_STATUSES)}"}), 400

    order["status"] = new_status
    order["updated_at"] = utc_now_iso()
    store.put_order(order)

    ntf = notifier.send(
        event_type="ORDER_STATUS_UPDATED",
        recipient=order["customer_email"],
        subject=f"Order Update ({new_status}) — {order_id}",
        message=(
            f"Dear {order['customer_name']}, your Svarna Heritage order {order_id} "
            f"is now '{new_status}'. Total: {format_inr(order['total_inr'])}."
        ),
        metadata={"owner_id": order["owner_id"], "order_id": order_id, "status": new_status},
    )
    return jsonify({"message": f"Order {order_id} updated to '{new_status}'.", "order": order, "notification": ntf})


# ---------------------------------------------------------------------------
# Notifications & Admin Analytics APIs
# ---------------------------------------------------------------------------
@app.route("/api/notifications", methods=["GET"])
def api_list_notifications():
    user = get_current_user()
    if user and user.get("role") == "admin" and request.args.get("scope") == "all":
        ntfs = store.list_notifications()
    else:
        email = user["email"] if user else None
        ntfs = store.list_notifications(recipient=email, owner_id=get_owner_id())
    return jsonify({"notifications": ntfs})


@app.route("/api/notifications/test", methods=["POST"])
@admin_required_api
def api_test_notification():
    user = get_current_user()
    ntf = notifier.send(
        event_type="TEST_NOTIFICATION",
        recipient=user["email"],
        subject="Svarna Heritage SNS Test Notification",
        message=f"Test alert triggered from the Store Admin dashboard in '{store.mode}' mode ({AWS_REGION}).",
        metadata={"owner_id": user["user_id"]},
    )
    return jsonify({"message": "Test notification dispatched.", "notification": ntf})


@app.route("/api/quiz/history", methods=["GET"])
def api_quiz_history():
    attempts = store.list_quiz_attempts(get_owner_id())
    return jsonify({"attempts": attempts})


@app.route("/api/admin/summary", methods=["GET"])
@admin_required_api
def api_admin_summary():
    jewelry = store.list_jewelry()
    orders = store.list_orders()
    coupons = store.list_coupons()
    notifications = store.list_notifications()

    active_orders = [o for o in orders if o.get("status") != "Cancelled"]
    revenue = sum(int(o.get("total_inr", 0)) for o in active_orders)
    discounts_given = sum(int(o.get("discount_inr", 0)) for o in active_orders)
    low_stock = [j for j in jewelry if int(j.get("stock", 0)) <= LOW_STOCK_THRESHOLD]

    return jsonify(
        {
            "total_catalog_items": len(jewelry),
            "low_stock_count": len(low_stock),
            "low_stock_items": low_stock,
            "total_orders": len(orders),
            "revenue_inr": revenue,
            "discounts_given_inr": discounts_given,
            "total_coupons": len(coupons),
            "quiz_coupons_issued": sum(1 for c in coupons if c.get("source") == "quiz"),
            "notifications_count": len(notifications),
            "mode": store.mode,
            "mode_note": MODE_STATUS_NOTE,
            "sns_topic_configured": bool(SNS_TOPIC_ARN),
            "tables": TABLE_NAMES,
        }
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "false").strip().lower() in ("1", "true", "yes")
    print("=" * 68)
    print("  SVARNA HERITAGE — South Indian Wedding Jewelry Online")
    print(f"  Storage Mode : {store.mode.upper()} ({MODE_STATUS_NOTE})")
    print(f"  URL          : http://{host}:{port}")
    print("  Demo Admin   : admin@svarnaheritage.in / Heritage@2026")
    print("  Demo Bride   : ananya@example.com / Bridal@2026")
    print("=" * 68)
    app.run(host=host, port=port, debug=debug)
