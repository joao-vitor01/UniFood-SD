import re

from django import forms
from .models import Cliente


def normalizar_cpf_formatado(valor):
    digitos = re.sub(r'[^0-9]', '', str(valor or ''))
    if len(digitos) == 11:
        return f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}'
    return (valor or '').strip()


class CadastroClienteForm(forms.ModelForm):
    username = forms.CharField(label="Usuário (Login)", max_length=150)
    senha = forms.CharField(label="Senha", widget=forms.PasswordInput)
    confirmar_senha = forms.CharField(label="Confirmar Senha", widget=forms.PasswordInput)

    class Meta:
        model = Cliente
        fields = ['nome', 'cpf', 'email']

    def clean_cpf(self):
        return normalizar_cpf_formatado(self.cleaned_data.get('cpf'))

    def clean(self):
        cleaned_data = super().clean()
        senha = cleaned_data.get("senha")
        confirmar_senha = cleaned_data.get("confirmar_senha")

        if senha and confirmar_senha and senha != confirmar_senha:
            raise forms.ValidationError("As senhas não coincidem.")
        return cleaned_data
    
