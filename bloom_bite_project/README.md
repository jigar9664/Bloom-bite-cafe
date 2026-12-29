# Bloom & Bite Cafe — Django Frontend Template

A responsive, modern-premium cafe website starter built with Django templates, HTML, CSS and a small amount of JavaScript.

## Included
- Home, Menu, About, Reservation and Contact pages
- Shared Django base template and navigation
- Responsive CSS
- Mobile navigation toggle and menu category filter
- Sample content only; no database or booking submission is connected yet

## Add to an existing Django project

1. Copy the `cafe/` folder into your Django project.
2. Add `"cafe"` to `INSTALLED_APPS` in `settings.py`.
3. In your project-level `urls.py`, include:

```python
from django.urls import include, path

urlpatterns = [
    path("", include("cafe.urls")),
]
```

4. Ensure your settings contain:
```python
STATIC_URL = "static/"
```

5. Run:
```bash
python manage.py runserver
```

6. Open `http://127.0.0.1:8000/`.

## Important before presentation
- Replace the sample phone number, address, opening hours and social links with approved details.
- The reservation form is a frontend demonstration only. It does not save bookings or send email.
- Menu items and prices are sample content.
- Use your own licensed images before publishing.

## Suggested next milestones
1. Get faculty approval for the layout and page structure.
2. Add Django models for menu categories/items and reservations.
3. Add form validation, booking persistence and admin management.
4. Add deployment, SEO metadata and accessibility checks.
