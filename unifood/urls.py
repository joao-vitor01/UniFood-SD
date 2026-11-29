"""unifood URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path
from cantina.views import cadastrar_categoria, estoque_diario, home, listar_produtos
from clientes.views import pagamento

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', home, name='home'),
    path('categoria/nova/', cadastrar_categoria, name='nova_categoria'),
    path('produtos/', listar_produtos, name='produtos'),
    path('estoque/', estoque_diario, name='estoque_diario'),
    path('pagamento/', pagamento, name='pagamento'),
]
