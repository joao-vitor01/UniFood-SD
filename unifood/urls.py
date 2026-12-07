from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from cantina.views import (
    atualizar_estoque,
    avancar_status_pedido,
    cadastrar_categoria,
    cadastrar_produto,
    cardapio_cliente,
    confirmar_pagamento_balcao,
    estoque_diario,
    home,
    listar_produtos,
    pagamento,
    redirecionar_pos_login,
)
from clientes.views import (
    adicionar_ao_carrinho,
    atualizar_carrinho,
    cadastrar_cliente,
    finalizar_pedido,
    meus_pedidos,
    pagamento_pedido,
    status_pagamento_pedido,
    ver_carrinho,
    verificar_pagamento_pedido,
)

urlpatterns = [
    path('', home, name='home'),
    path('pedidos/<int:pedido_id>/avancar/', avancar_status_pedido, name='avancar_status_pedido'),

    path('login/', auth_views.LoginView.as_view(template_name='registration/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('redirecionar/', redirecionar_pos_login, name='redirecionar_pos_login'),

    path(
        'recuperar-senha/',
        auth_views.PasswordResetView.as_view(
            template_name='registration/password_reset_form.html',
            email_template_name='registration/password_reset_email.txt',
            html_email_template_name='registration/password_reset_email.html',
            subject_template_name='registration/password_reset_subject.txt',
        ),
        name='password_reset',
    ),
    path(
        'recuperar-senha/enviado/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='registration/password_reset_done.html',
        ),
        name='password_reset_done',
    ),
    path(
        'recuperar-senha/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='registration/password_reset_confirm.html',
        ),
        name='password_reset_confirm',
    ),
    path(
        'recuperar-senha/concluido/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='registration/password_reset_complete.html',
        ),
        name='password_reset_complete',
    ),

    path('cadastro/', cadastrar_cliente, name='cadastrar_cliente'),
    path('cardapio/', cardapio_cliente, name='cardapio_cliente'),
    path('meus-pedidos/', meus_pedidos, name='meus_pedidos'),

    path('carrinho/', ver_carrinho, name='carrinho'),
    path('carrinho/adicionar/<int:produto_id>/', adicionar_ao_carrinho, name='carrinho_adicionar'),
    path('carrinho/atualizar/<int:produto_id>/', atualizar_carrinho, name='carrinho_atualizar'),
    path('carrinho/finalizar/', finalizar_pedido, name='carrinho_finalizar'),

    path('pedidos/<int:pedido_id>/pagamento/', pagamento_pedido, name='pagamento_pedido'),
    path('pedidos/<int:pedido_id>/pagamento/status/', status_pagamento_pedido, name='status_pagamento_pedido'),
    path('pedidos/<int:pedido_id>/pagamento/verificar/', verificar_pagamento_pedido, name='verificar_pagamento_pedido'),

    path('categoria/nova/', cadastrar_categoria, name='nova_categoria'),
    path('produto/novo/', cadastrar_produto, name='novo_produto'),
    path('produtos/', listar_produtos, name='produtos'),
    path('estoque/', estoque_diario, name='estoque_diario'),
    path('estoque/<int:estoque_id>/atualizar/', atualizar_estoque, name='atualizar_estoque'),
    path('pagamento/', pagamento, name='pagamento'),
    path('pagamento/<int:pagamento_id>/confirmar/', confirmar_pagamento_balcao, name='confirmar_pagamento_balcao'),

    path('i18n/', include('django.conf.urls.i18n')),
    path('api/v1/', include('api.urls')),

    path('admin/', admin.site.urls),
]