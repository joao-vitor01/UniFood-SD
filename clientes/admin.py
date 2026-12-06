from django.contrib import admin
from .models import CanalCliente, Cliente, Pedido, ItemPedido, Pagamento


class CanalClienteInline(admin.TabularInline):
    model = CanalCliente
    extra = 0
    fields = ('canal', 'identificador', 'criado_em')
    readonly_fields = ('criado_em',)


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ('nome', 'cpf', 'email', 'user')
    search_fields = ('nome', 'cpf', 'email', 'user__username')
    ordering = ('nome',)
    inlines = [CanalClienteInline]
    fieldsets = (
        ('Dados Pessoais', {
            'fields': ('nome', 'cpf', 'email'),
        }),
        ('Conta de Acesso', {
            'fields': ('user',),
        }),
    )


@admin.register(CanalCliente)
class CanalClienteAdmin(admin.ModelAdmin):
    list_display = ('cliente', 'canal', 'identificador', 'criado_em')
    list_filter = ('canal',)
    search_fields = ('cliente__nome', 'cliente__cpf', 'identificador')
    readonly_fields = ('criado_em',)
    fieldsets = (
        ('Vínculo de Canal', {
            'fields': ('cliente', 'canal', 'identificador'),
        }),
        ('Auditoria', {
            'fields': ('criado_em',),
        }),
    )


class ItemPedidoInline(admin.TabularInline):
    model = ItemPedido
    extra = 0


class PagamentoInline(admin.StackedInline):
    model = Pagamento
    extra = 0
    fields = ('metodo', 'status', 'external_id', 'expira_em', 'confirmado_em')
    readonly_fields = ('external_id', 'expira_em', 'confirmado_em')


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = ('id', 'codigo_retirada', 'cliente', 'status', 'total_formatado', 'criado_em')
    list_filter = ('status', 'criado_em')
    search_fields = ('cliente__nome', 'codigo_retirada', 'cliente__cpf')
    readonly_fields = ('criado_em', 'total_formatado')
    date_hierarchy = 'criado_em'
    ordering = ('-criado_em',)
    inlines = [ItemPedidoInline, PagamentoInline]
    fieldsets = (
        ('Identificação do Pedido', {
            'fields': ('cliente', 'codigo_retirada'),
        }),
        ('Acompanhamento', {
            'fields': ('status', 'total_formatado', 'criado_em'),
        }),
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related('cliente', 'pagamento')
            .prefetch_related('itens__produto')
        )

    def total_formatado(self, obj):
        if not obj.pk:
            return '—'
        return f"R$ {obj.total:.2f}".replace('.', ',')
    total_formatado.short_description = 'Total'


@admin.register(Pagamento)
class PagamentoAdmin(admin.ModelAdmin):
    list_display = ('pedido', 'metodo', 'status', 'external_id', 'confirmado_em')
    list_filter = ('status', 'metodo')
    search_fields = ('pedido__codigo_retirada', 'pedido__cliente__nome', 'external_id')
    readonly_fields = ('external_id', 'ticket_url', 'expira_em', 'confirmado_em')
    fieldsets = (
        ('Dados do Pagamento', {
            'fields': ('pedido', 'metodo', 'status'),
        }),
        ('Integração Pix / Auditoria', {
            'fields': ('external_id', 'ticket_url', 'expira_em', 'confirmado_em'),
        }),
    )
