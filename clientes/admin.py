from django.contrib import admin
from .models import CanalCliente, Cliente, Pedido, ItemPedido, Pagamento


class CanalClienteInline(admin.TabularInline):
    model = CanalCliente
    extra = 0


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ('nome', 'cpf', 'email')
    search_fields = ('nome', 'cpf', 'email')
    inlines = [CanalClienteInline]


@admin.register(CanalCliente)
class CanalClienteAdmin(admin.ModelAdmin):
    list_display = ('cliente', 'canal', 'identificador', 'criado_em')
    list_filter = ('canal',)
    search_fields = ('cliente__nome', 'cliente__cpf', 'identificador')

class ItemPedidoInline(admin.TabularInline):
    model = ItemPedido
    extra = 0

class PagamentoInline(admin.StackedInline):
    model = Pagamento
    extra = 0

@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = ('id', 'cliente', 'status', 'codigo_retirada', 'criado_em')
    list_filter = ('status', 'criado_em')
    search_fields = ('cliente__nome', 'codigo_retirada', 'cliente__cpf')
    inlines = [ItemPedidoInline, PagamentoInline]

@admin.register(Pagamento)
class PagamentoAdmin(admin.ModelAdmin):
    list_display = ('pedido', 'status', 'metodo')
    list_filter = ('status', 'metodo')