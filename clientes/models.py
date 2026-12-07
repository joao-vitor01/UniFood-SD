from decimal import Decimal
import re
from django.db import models
from django.core.exceptions import ValidationError
from cantina.models import Produto
from django.contrib.auth.models import User

def formatar_cpf(valor):
    """Formata um CPF de 11 dígitos como 000.000.000-00 (mantém entrada limpa se incompleto)."""
    digitos = re.sub(r'[^0-9]', '', str(valor or ''))
    if len(digitos) == 11:
        return f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}'
    return (str(valor) if valor is not None else '').strip()


def validar_cpf(valor):
    cpf = re.sub(r'[^0-9]', '', str(valor))
    
    if len(cpf) != 11 or len(set(cpf)) == 1:
        raise ValidationError('CPF inválido.')
    
    for i in range(9, 11):
        soma = sum(int(cpf[num]) * ((i + 1) - num) for num in range(0, i))
        digito = ((soma * 10) % 11) % 10
        if digito != int(cpf[i]):
            raise ValidationError('CPF inválido.')


class Cliente(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil_cliente', null=True, blank=True)
    nome = models.CharField(max_length=200)
    cpf = models.CharField(max_length=14, unique=True, validators=[validar_cpf])
    email = models.EmailField(unique=True)

    def __str__(self):
        return self.nome


class CanalCliente(models.Model):
    class Canal(models.TextChoices):
        TELEGRAM = 'telegram', 'Telegram'
        WHATSAPP = 'whatsapp', 'WhatsApp'

    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name='canais')
    canal = models.CharField(max_length=30, choices=Canal.choices)
    identificador = models.CharField(max_length=100)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['canal', 'identificador'],
                name='uniq_canal_identificador',
            ),
        ]

    def __str__(self):
        return f"{self.cliente.nome} ({self.get_canal_display()}: {self.identificador})"


class Pedido(models.Model):
    STATUS_CHOICES = [
        ('recebido', 'Recebido'),
        ('preparo', 'Em Preparo'),
        ('pronto', 'Pronto'),
        ('entregue', 'Entregue'),
    ]

    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name='pedidos')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='recebido')
    codigo_retirada = models.CharField(max_length=10, unique=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['criado_em']

    def __str__(self):
        return f"Pedido {self.codigo_retirada} - {self.cliente.nome}"

    @property
    def total(self):
        """Calcula a soma total dos itens deste pedido dinamicamente."""
        return sum((item.subtotal for item in self.itens.all()), Decimal('0.00'))


class ItemPedido(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='itens')
    produto = models.ForeignKey(Produto, on_delete=models.CASCADE)
    quantidade = models.PositiveIntegerField(default=1)

    def __str__(self):
        return f"{self.quantidade}x {self.produto.nome}"

    @property
    def subtotal(self):
        return self.quantidade * self.produto.preco


class Pagamento(models.Model):
    STATUS_CHOICES = [
        ('pendente', 'Pendente'),
        ('confirmado', 'Confirmado'),
        ('recusado', 'Recusado'),
    ]

    pedido = models.OneToOneField(Pedido, on_delete=models.CASCADE, related_name='pagamento')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pendente')
    metodo = models.CharField(max_length=50, default='PIX')
    external_id = models.CharField(max_length=100, blank=True, default='', db_index=True)
    qr_code = models.TextField(blank=True, default='')
    qr_code_base64 = models.TextField(blank=True, default='')
    ticket_url = models.URLField(max_length=500, blank=True, default='')
    expira_em = models.DateTimeField(null=True, blank=True)
    confirmado_em = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Pagamento Pedido {self.pedido.codigo_retirada} - {self.status}"