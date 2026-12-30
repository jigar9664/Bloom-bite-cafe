from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from cafe.models import CafeTable, EventPackage, MenuCategory, MenuItem

CATEGORIES = [
    {"name": "Coffee", "slug": "coffee", "display_order": 1},
    {"name": "Cold Coffee", "slug": "cold-coffee", "display_order": 2},
    {"name": "Tea & Beverages", "slug": "tea-and-beverages", "display_order": 3},
    {"name": "Cafe Snacks", "slug": "cafe-snacks", "display_order": 4},
    {"name": "Desserts & Bakery", "slug": "desserts-and-bakery", "display_order": 5},
]

MENU_ITEMS = [
    ("BB-101", "Coffee", "Espresso", "120.00", "cafe/images/coffee-espresso.jpg", "Bold single shot pulled from freshly ground medium-dark roast Arabica beans with velvety crema."),
    ("BB-102", "Coffee", "Double Espresso", "160.00", "cafe/images/coffee-espresso.jpg", "Two intense, aromatic shots brewed for pure coffee depth and a lingering cocoa finish."),
    ("BB-103", "Coffee", "Americano", "140.00", "cafe/images/coffee-espresso.jpg", "Smooth double espresso lengthened with hot filtered water for a clean, balanced brew."),
    ("BB-104", "Coffee", "Cappuccino", "180.00", "cafe/images/coffee-cappuccino.jpg", "Equal parts espresso, steamed milk, and airy microfoam finished with delicate latte art."),
    ("BB-105", "Coffee", "Cafe Latte", "200.00", "cafe/images/coffee-latte.jpg", "Silky steamed milk poured over fresh espresso for a creamy, mellow everyday classic."),
    ("BB-106", "Coffee", "Flat White", "210.00", "cafe/images/coffee-latte.jpg", "Double ristretto layered with thin microfoam for a rich, velvety coffee-forward sip."),
    ("BB-107", "Coffee", "Mocha", "220.00", "cafe/images/coffee-mocha.jpg", "House espresso blended with dark cocoa and steamed milk, topped with chocolate swirls."),
    ("BB-108", "Coffee", "Caramel Macchiato", "230.00", "cafe/images/coffee-mocha.jpg", "Steamed milk marked with espresso and finished with buttery golden caramel drizzle."),
    ("BB-109", "Coffee", "Hazelnut Latte", "230.00", "cafe/images/coffee-latte.jpg", "Fragrant roasted hazelnut syrup folded into smooth espresso and velvety steamed milk."),
    ("BB-110", "Coffee", "Vanilla Latte", "220.00", "cafe/images/coffee-cappuccino.jpg", "Classic espresso latte sweetened gently with Madagascar vanilla bean notes."),
    ("BB-201", "Cold Coffee", "Classic Cold Coffee", "180.00", "cafe/images/cold-coffee.jpg", "Chilled house espresso whipped with creamy milk over ice until smooth and frothy."),
    ("BB-202", "Cold Coffee", "Iced Americano", "150.00", "cafe/images/cold-coffee.jpg", "Crisp double espresso poured over cold filtered water and crystal ice cubes."),
    ("BB-203", "Cold Coffee", "Iced Latte", "210.00", "cafe/images/cold-coffee.jpg", "Chilled milk layered over ice and fresh espresso for a refreshing cafe staple."),
    ("BB-204", "Cold Coffee", "Iced Mocha", "230.00", "cafe/images/cold-coffee.jpg", "Cold milk, dark chocolate sauce, and espresso served chilled over ice."),
    ("BB-205", "Cold Coffee", "Caramel Frappe", "250.00", "cafe/images/cold-coffee.jpg", "Ice-blended cold coffee spun with caramel and topped with a silky froth."),
    ("BB-206", "Cold Coffee", "Chocolate Frappe", "250.00", "cafe/images/cold-coffee.jpg", "Rich cocoa and cold espresso blended thick with ice for chocolate lovers."),
    ("BB-301", "Tea & Beverages", "Masala Chai", "110.00", "cafe/images/tea-masala-chai.jpg", "Assam tea slow-brewed with crushed green cardamom, ginger, cinnamon, and warm milk."),
    ("BB-302", "Tea & Beverages", "Green Tea", "120.00", "cafe/images/tea-green-tea.jpg", "Light, aromatic whole-leaf green tea steeped gently for a calm, clean finish."),
    ("BB-303", "Tea & Beverages", "Hot Chocolate", "210.00", "cafe/images/tea-hot-chocolate.jpg", "Melted dark couverture chocolate whisked into steamed milk for cozy warmth."),
    ("BB-304", "Tea & Beverages", "Matcha Latte", "240.00", "cafe/images/tea-matcha.jpg", "Ceremonial-grade green matcha whisked into silky steamed milk with microfoam."),
    ("BB-401", "Cafe Snacks", "Garlic Bread", "150.00", "cafe/images/snack-sandwich.jpg", "Toasted baguette slices brushed with roasted garlic butter, parsley, and sea salt."),
    ("BB-402", "Cafe Snacks", "Grilled Sandwich", "190.00", "cafe/images/snack-sandwich.jpg", "Golden sourdough pressed with garden veggies, melted cheese, and herb spread."),
    ("BB-403", "Cafe Snacks", "Cheese Sandwich", "180.00", "cafe/images/snack-sandwich.jpg", "Crisp toasted bread filled with a warm three-cheese melt and cracked black pepper."),
    ("BB-404", "Cafe Snacks", "French Fries", "140.00", "cafe/images/snack-puff-fries.jpg", "Crisp golden potato fries tossed lightly in sea salt and served warm."),
    ("BB-405", "Cafe Snacks", "Veg Puff", "90.00", "cafe/images/snack-puff-fries.jpg", "Flaky baked puff pastry stuffed with lightly spiced vegetables and herbs."),
    ("BB-501", "Desserts & Bakery", "Chocolate Brownie", "160.00", "cafe/images/dessert-brownie.jpg", "Warm, fudgy dark chocolate brownie with a crisp top and cocoa dusting."),
    ("BB-502", "Desserts & Bakery", "Chocolate Croissant", "180.00", "cafe/images/dessert-croissant.jpg", "Flaky butter croissant baked golden and paired with rich dark chocolate ganache."),
    ("BB-503", "Desserts & Bakery", "Blueberry Muffin", "150.00", "cafe/images/dessert-muffin.jpg", "Tender vanilla crumb muffin studded with juicy blueberries and a sugared dome."),
    ("BB-504", "Desserts & Bakery", "Cheesecake", "240.00", "cafe/images/dessert-cheesecake.jpg", "Creamy baked cheesecake on a crisp biscuit base topped with berry compote."),
    ("BB-505", "Desserts & Bakery", "Chocolate Pastry", "170.00", "cafe/images/dessert-brownie.jpg", "Layered dark chocolate sponge and silky ganache finished for pure indulgence."),
]

CAFE_TABLES = [
    ("Table 1", 1),
    ("Table 2", 1),
    ("Table 3", 1),
    ("Table 4", 1),
    ("Table 5", 2),
    ("Table 6", 2),
    ("Table 7", 2),
    ("Table 8", 2),
    ("Table 9", 2),
    ("Table 10", 2),
    ("Table 11", 4),
    ("Table 12", 4),
    ("Table 13", 4),
    ("Table 14", 4),
    ("Table 15", 4),
    ("Table 16", 4),
]

EVENT_PACKAGES = [
    {
        "name": "Classic Cafe Table",
        "price": Decimal("0.00"),
        "max_guests": 4,
        "default_duration_minutes": 60,
        "is_full_lounge": False,
        "description": "Reserved dine-in seating up to 4 guests; pay only for menu items ordered.",
    },
    {
        "name": "Celebration Setup",
        "price": Decimal("1499.00"),
        "max_guests": 4,
        "default_duration_minutes": 120,
        "is_full_lounge": False,
        "description": "Decorated 4-seat table, welcome coffees or chai, and warm brownie platter.",
    },
    {
        "name": "Group Coffee Bar",
        "price": Decimal("2999.00"),
        "max_guests": 4,
        "default_duration_minutes": 120,
        "is_full_lounge": False,
        "description": "Seating up to 4 guests, signature drinks of choice, and shared snacks & puffs board.",
    },
    {
        "name": "Full Lounge Booking",
        "price": Decimal("7999.00"),
        "max_guests": 40,
        "default_duration_minutes": 180,
        "is_full_lounge": True,
        "description": "Private 16-table lounge up to 40 guests, curated coffee & bakery spread, and dedicated host.",
    },
]


class Command(BaseCommand):
    help = "Idempotently seed Bloom & Bite Cafe categories, menu items, tables, and event packages."

    @transaction.atomic
    def handle(self, *args, **options):
        cat_map = {}
        for cat in CATEGORIES:
            obj, _ = MenuCategory.objects.update_or_create(
                slug=cat["slug"],
                defaults={"name": cat["name"], "display_order": cat["display_order"], "is_active": True},
            )
            cat_map[cat["name"]] = obj

        for code, cat_name, name, price, image_path, desc in MENU_ITEMS:
            MenuItem.objects.update_or_create(
                item_code=code,
                defaults={
                    "category": cat_map[cat_name],
                    "name": name,
                    "price": Decimal(price),
                    "image_path": image_path,
                    "description": desc,
                    "is_available": True,
                },
            )

        for label, capacity in CAFE_TABLES:
            CafeTable.objects.update_or_create(
                table_label=label,
                defaults={"capacity": capacity, "is_active": True},
            )

        for pkg in EVENT_PACKAGES:
            EventPackage.objects.update_or_create(
                name=pkg["name"],
                defaults={
                    "price": pkg["price"],
                    "max_guests": pkg["max_guests"],
                    "default_duration_minutes": pkg["default_duration_minutes"],
                    "is_full_lounge": pkg["is_full_lounge"],
                    "description": pkg["description"],
                    "is_active": True,
                },
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded: {MenuCategory.objects.count()} categories, "
                f"{MenuItem.objects.count()} menu items, "
                f"{CafeTable.objects.count()} tables, "
                f"{EventPackage.objects.count()} event packages."
            )
        )
