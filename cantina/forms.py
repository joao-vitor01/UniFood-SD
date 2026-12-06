from django import forms
from .models import Categoria, Produto

class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ['nome'] 

    def clean_nome(self):
        nome = self.cleaned_data.get('nome') or ''
        tem_numero = any(char.isdigit() for char in nome)

        if tem_numero:
            raise forms.ValidationError("O nome da categoria não pode conter números.")
        return nome

class ProdutoForm(forms.ModelForm):
    estoque_inicial = forms.IntegerField(
        label='Estoque inicial (opcional)',
        min_value=0,
        initial=0,
        required=False,
        widget=forms.NumberInput(attrs={'class': 'form-input', 'min': '0'}),
    )

    class Meta:
        model = Produto
        fields = ['nome', 'categoria', 'preco']
        widgets = {
            'nome': forms.TextInput(attrs={'class': 'form-input'}),
            'categoria': forms.Select(attrs={'class': 'form-input'}),
            'preco': forms.NumberInput(attrs={'class': 'form-input', 'min': '0.01', 'step': '0.01'}),
        }
