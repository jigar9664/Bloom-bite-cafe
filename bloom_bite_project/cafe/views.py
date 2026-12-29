from django.shortcuts import render


def home(request):
    return render(request, "cafe/home.html")


def menu(request):
    return render(request, "cafe/menu.html")


def about(request):
    return render(request, "cafe/about.html")


def reservation(request):
    return render(request, "cafe/reservation.html")


def contact(request):
    return render(request, "cafe/contact.html")
