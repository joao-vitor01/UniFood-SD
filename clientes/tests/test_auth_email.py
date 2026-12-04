import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente


class EmailERecuperacaoSenhaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='estudante_reset',
            email='estudante@univasf.edu.br',
            password='SenhaAntiga#2026',
        )

    def test_login_exibe_link_esqueci_minha_senha(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('password_reset'))
        self.assertContains(response, 'Esqueci minha senha')

    def test_fluxo_completo_recuperacao_de_senha(self):
        resp_post = self.client.post(
            reverse('password_reset'),
            {'email': self.user.email},
        )
        self.assertRedirects(resp_post, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)

        email_enviado = mail.outbox[0]
        self.assertEqual(email_enviado.subject, '[UniFood] Recuperação de senha')
        self.assertEqual(email_enviado.to, [self.user.email])
        self.assertEqual(len(email_enviado.alternatives), 1)
        self.assertEqual(email_enviado.alternatives[0][1], 'text/html')

        match = re.search(r'/recuperar-senha/[^\s]+', email_enviado.body)
        self.assertIsNotNone(match, 'Link de redefinição não encontrado no corpo do e-mail.')
        reset_path = match.group(0)

        resp_confirm = self.client.get(reset_path, follow=True)
        self.assertEqual(resp_confirm.status_code, 200)
        self.assertTrue(resp_confirm.context['validlink'])
        self.assertContains(resp_confirm, 'Definir nova senha')

        post_url = resp_confirm.request['PATH_INFO']
        resp_nova_senha = self.client.post(
            post_url,
            {
                'new_password1': 'NovaSenhaForte#2026',
                'new_password2': 'NovaSenhaForte#2026',
            },
        )
        self.assertRedirects(resp_nova_senha, reverse('password_reset_complete'))

        resp_complete = self.client.get(reverse('password_reset_complete'))
        self.assertEqual(resp_complete.status_code, 200)
        self.assertContains(resp_complete, 'Senha atualizada!')

        self.assertFalse(self.client.login(username='estudante_reset', password='SenhaAntiga#2026'))
        self.assertTrue(self.client.login(username='estudante_reset', password='NovaSenhaForte#2026'))

        # Token já utilizado não pode ser reaproveitado
        resp_reuso = self.client.get(reset_path, follow=True)
        self.assertEqual(resp_reuso.status_code, 200)
        self.assertFalse(resp_reuso.context['validlink'])
        self.assertContains(resp_reuso, 'inválido ou já expirou')

    def test_recuperacao_email_inexistente_nao_envia_email(self):
        response = self.client.post(
            reverse('password_reset'),
            {'email': 'nao-existe@univasf.edu.br'},
        )
        self.assertRedirects(response, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 0)

    def test_token_invalido_exibe_aviso_sem_erro(self):
        url = reverse('password_reset_confirm', args=['MQ', 'token-invalido'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['validlink'])
        self.assertContains(response, 'inválido ou já expirou')

    def test_cadastro_envia_email_boas_vindas(self):
        response = self.client.post(
            reverse('cadastrar_cliente'),
            {
                'nome': 'Fernanda Costa',
                'cpf': '529.982.247-25',
                'email': 'fernanda@univasf.edu.br',
                'username': 'fernanda_costa',
                'senha': 'SenhaSegura#2026',
                'confirmar_senha': 'SenhaSegura#2026',
            },
        )
        self.assertRedirects(response, reverse('login'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, '[UniFood] Bem-vindo(a) à Cantina Universitária!')
        self.assertEqual(mail.outbox[0].to, ['fernanda@univasf.edu.br'])
        self.assertIn('fernanda_costa', mail.outbox[0].body)

    @patch('clientes.views.send_mail', side_effect=OSError('smtp indisponivel'))
    def test_cadastro_continua_funcionando_se_smtp_falhar(self, _mock_send_mail):
        response = self.client.post(
            reverse('cadastrar_cliente'),
            {
                'nome': 'Gabriel Alves',
                'cpf': '111.444.777-35',
                'email': 'gabriel@univasf.edu.br',
                'username': 'gabriel_alves',
                'senha': 'SenhaSegura#2026',
                'confirmar_senha': 'SenhaSegura#2026',
            },
        )
        self.assertRedirects(response, reverse('login'))
        self.assertTrue(User.objects.filter(username='gabriel_alves').exists())
        self.assertTrue(Cliente.objects.filter(email='gabriel@univasf.edu.br').exists())
