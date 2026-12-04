from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from cantina.views import (
    avancar_status_pedido,
    cadastrar_categoria,
    cardapio_cliente,
    estoque_diario,
    home,
    listar_produtos,
    pagamento,
    redirecionar_pos_login,
)
from clientes.views import cadastrar_cliente

urlpatterns = [
    path('', home, name='home'),
    path('pedidos/<int:pedido_id>/avancar/', avancar_status_pedido, name='avancar_status_pedido'),

    path('login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('redirecionar/', redirecionar_pos_login, name='redirecionar_pos_login'),

    path('cadastro/', cadastrar_cliente, name='cadastrar_cliente'),
    path('cardapio/', cardapio_cliente, name='cardapio_cliente'),

    path('categoria/nova/', cadastrar_categoria, name='nova_categoria'),
    path('produtos/', listar_produtos, name='produtos'),
    path('estoque/', estoque_diario, name='estoque_diario'),
    path('pagamento/', pagamento, name='pagamento'),

    path('api/v1/', include('api.urls')),

    path('admin/', admin.site.urls),
]