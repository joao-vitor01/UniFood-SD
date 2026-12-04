from django.contrib import admin
from django.shortcuts import redirect
from .models import Categoria, Produto, EstoqueDiario

admin.site.site_header = 'UniFood — Administração da Cantina'
admin.site.site_title = 'UniFood Admin'
admin.site.index_title = 'Painel de Gestão'


class EstoqueDiarioInline(admin.TabularInline):
    model = EstoqueDiario
    extra = 0
    fields = ('quantidade', 'data')
    readonly_fields = ('data',)


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ('nome',)
    search_fields = ('nome',)
    ordering = ('nome',)
    fieldsets = (
        ('Identificação', {
            'fields': ('nome',),
        }),
    )

    def add_view(self, request, form_url='', extra_context=None):
        return redirect('nova_categoria')


@admin.register(Produto)
class ProdutoAdmin(admin.ModelAdmin):
    list_display = ('nome', 'categoria', 'preco')
    list_filter = ('categoria',)
    search_fields = ('nome', 'categoria__nome')
    ordering = ('categoria__nome', 'nome')
    inlines = [EstoqueDiarioInline]
    fieldsets = (
        ('Dados do Produto', {
            'fields': ('nome', 'categoria'),
        }),
        ('Precificação', {
            'fields': ('preco',),
        }),
    )


@admin.register(EstoqueDiario)
class EstoqueDiarioAdmin(admin.ModelAdmin):
    list_display = ('produto', 'quantidade', 'data')
    list_filter = ('data', 'produto__categoria')
    search_fields = ('produto__nome',)
    readonly_fields = ('data',)
    date_hierarchy = 'data'
    ordering = ('-data', 'produto__nome')
    fieldsets = (
        ('Controle de Estoque', {
            'fields': ('produto', 'quantidade'),
        }),
        ('Registro', {
            'fields': ('data',),
        }),
    )
