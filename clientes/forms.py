from django import forms
from .models import Cliente, formatar_cpf


class CadastroClienteForm(forms.ModelForm):
    username = forms.CharField(label="Usuário (Login)", max_length=150)
    senha = forms.CharField(
        label="Senha",
        min_length=8,
        error_messages={"min_length": "A senha deve ter no mínimo 8 caracteres."},
        widget=forms.PasswordInput,
    )
    confirmar_senha = forms.CharField(label="Confirmar Senha", widget=forms.PasswordInput)

    class Meta:
        model = Cliente
        fields = ['nome', 'cpf', 'email']

    def clean_cpf(self):
        return formatar_cpf(self.cleaned_data.get('cpf'))

    def clean(self):
        cleaned_data = super().clean()
        senha = cleaned_data.get("senha")
        confirmar_senha = cleaned_data.get("confirmar_senha")

        if senha and confirmar_senha and senha != confirmar_senha:
            raise forms.ValidationError("As senhas não coincidem.")
        return cleaned_data
    
