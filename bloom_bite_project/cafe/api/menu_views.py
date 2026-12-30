from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from cafe.models import MenuCategory, MenuItem

from .permissions import IsCafeAdmin
from .pricing import load_active_markup_maps
from .serializers import MenuCategorySerializer, MenuItemSerializer


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Resource cannot be deleted because it is referenced by existing records."
    default_code = "referenced_resource"


class PublicMenuCategoryListView(APIView):
    """Public, read-only list of active menu categories."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        categories = MenuCategory.objects.filter(is_active=True).order_by("display_order", "name")
        return Response(MenuCategorySerializer(categories, many=True).data, status=status.HTTP_200_OK)


class PublicMenuItemListView(APIView):
    """Public, read-only menu catalog with category, search, and availability filtering."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        qs = MenuItem.objects.select_related("category").filter(category__is_active=True).order_by(
            "category__display_order", "item_code"
        )
        category_slug = (request.query_params.get("category") or "").strip()
        if category_slug and category_slug != "*":
            qs = qs.filter(category__slug=category_slug)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(description__icontains=search)
                | Q(category__name__icontains=search)
                | Q(item_code__icontains=search)
            )

        available_param = (request.query_params.get("available") or "").strip().lower()
        if available_param in ("true", "1", "yes"):
            qs = qs.filter(is_available=True)
        elif available_param in ("false", "0", "no"):
            qs = qs.filter(is_available=False)

        featured_param = (request.query_params.get("featured") or "").strip().lower()
        if featured_param in ("true", "1", "yes"):
            featured_codes = [
                "BB-101", "BB-104", "BB-105", "BB-108", "BB-201",
                "BB-301", "BB-304", "BB-402", "BB-501", "BB-502",
            ]
            featured_qs = qs.filter(item_code__in=featured_codes)
            qs = featured_qs if featured_qs.exists() else qs[:10]

        return Response(
            MenuItemSerializer(qs, many=True, context={"markup_maps": load_active_markup_maps()}).data,
            status=status.HTTP_200_OK,
        )


class PublicMenuItemDetailView(APIView):
    """Public, read-only detail view for a single active-category menu item."""

    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request, pk):
        item = get_object_or_404(MenuItem.objects.select_related("category"), pk=pk, category__is_active=True)
        return Response(
            MenuItemSerializer(item, context={"markup_maps": load_active_markup_maps()}).data,
            status=status.HTTP_200_OK,
        )


class AdminMenuCategoryListCreateView(APIView):
    """Admin-only list and creation of menu categories."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        categories = MenuCategory.objects.all().order_by("display_order", "name")
        return Response(MenuCategorySerializer(categories, many=True).data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = MenuCategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        category = serializer.save()
        return Response(MenuCategorySerializer(category).data, status=status.HTTP_201_CREATED)


class AdminMenuCategoryDetailView(APIView):
    """Admin-only update or safe deletion of a menu category."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "patch", "delete", "options"]

    def get(self, request, pk):
        category = get_object_or_404(MenuCategory, pk=pk)
        return Response(MenuCategorySerializer(category).data, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        category = get_object_or_404(MenuCategory, pk=pk)
        serializer = MenuCategorySerializer(category, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        category = get_object_or_404(MenuCategory, pk=pk)
        if category.items.exists():
            raise ConflictError(
                detail="Cannot delete a category that contains menu items. Deactivate it instead.",
                code="referenced_category",
            )
        category.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminMenuItemListCreateView(APIView):
    """Admin-only list and creation of menu items."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        items = MenuItem.objects.select_related("category").all().order_by("category__display_order", "item_code")
        return Response(
            MenuItemSerializer(items, many=True, context={"markup_maps": load_active_markup_maps()}).data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = MenuItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.save()
        return Response(MenuItemSerializer(item).data, status=status.HTTP_201_CREATED)


class AdminMenuItemDetailView(APIView):
    """Admin-only update or protected deletion of a menu item."""

    permission_classes = [IsCafeAdmin]
    http_method_names = ["get", "patch", "delete", "options"]

    def get(self, request, pk):
        item = get_object_or_404(MenuItem.objects.select_related("category"), pk=pk)
        return Response(
            MenuItemSerializer(item, context={"markup_maps": load_active_markup_maps()}).data,
            status=status.HTTP_200_OK,
        )

    def patch(self, request, pk):
        item = get_object_or_404(MenuItem.objects.select_related("category"), pk=pk)
        serializer = MenuItemSerializer(item, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        item = get_object_or_404(MenuItem, pk=pk)
        if item.order_items.exists():
            raise ConflictError(
                detail="Cannot delete a menu item referenced by historical orders. Mark it Sold Out instead.",
                code="referenced_menu_item",
            )
        item.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
