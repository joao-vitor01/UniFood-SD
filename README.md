# UniFood 🍔

Sistema distribuído de gestão de pedidos, estoque e pagamentos para cantinas universitárias (UNIVASF — disciplina de **Sistemas Distribuídos**).

- **Produção (Azure IaaS + HTTPS):** https://unifood.site
- **Healthcheck público:** https://unifood.site/api/v1/health/
- **Canal de autoatendimento no Telegram:** `@unifood_telegrambot`

---

## Principais Funcionalidades

- **Autoatendimento Web (Estudantes):**
  - Cardápio público (`/cardapio/`) com carrinho persistido em **sessão anônima** (`request.session`), exigindo login apenas na finalização.
  - Escolha entre **Pix Online** (QR Code + Copia-e-Cola via Mercado Pago) e **Pagar no Balcão**.
  - Acompanhamento em tempo real (`/pedidos/<id>/pagamento/`) e histórico paginado (`/meus-pedidos/`).
  - Cadastro com validação real de CPF, vínculo automático de contas criadas previamente no Telegram, e-mail HTML de boas-vindas e fluxo completo de **recuperação de senha** (`/recuperar-senha/`).
- **Painel Operacional da Cantina (Equipe `is_staff` / `is_superuser`):**
  - **Kanban de pedidos** (`/`): *Recebido → Em Preparo → Pronto → Entregue*, publicando eventos assíncronos no Redis a cada mudança de status.
  - **Gestão de catálogo** (`/produtos/`, `/categoria/nova/`, `/produto/novo/`), **Estoque Diário** com ajuste inline (`/estoque/`) e **Pagamentos** com confirmação manual para pedidos no balcão (`/pagamento/`), todos com paginação (`Paginator`) e humanização (`django.contrib.humanize`).
  - **Django Admin** (`/admin/`) customizado com `fieldsets`, inlines (`EstoqueDiarioInline`, `ItemPedidoInline`, `PagamentoInline`), filtros e busca.
- **Internacionalização (`i18n` — PT-BR / EN):**
  - Seletor `PT | EN` na interface (`/i18n/setlang/`), `LocaleMiddleware` e catálogo compilado em `locale/en/LC_MESSAGES/django.{po,mo}`.
- **Microsserviço Bot Telegram (`services/telegram_bot/`):**
  - Processo e container independentes, **stateless** (sessões e carrinho armazenados no Redis com TTL).
  - Opera exclusivamente via API REST `/api/v1/` (sem acesso direto ao banco de dados).
  - Recebe eventos da fila Redis (`BLPOP`) para notificar automaticamente confirmação de pagamento e avanço do pedido no Kanban.

---

## Arquitetura Distribuída

```mermaid
flowchart LR
    U["Navegador (Web)"] -->|HTTPS 443| C["Caddy (Reverse Proxy + TLS)"]
    MP["Mercado Pago (Orders API / Webhook)"] -->|HTTPS Webhook HMAC| C
    C -->|HTTP interno| W["UniFood Core (Django + Gunicorn)"]

    W <--> DB[("PostgreSQL 15")]
    W <--> R[("Redis 7 AOF")]
    W -->|SMTP 587| S["Resend SMTP (unifood.site)"]
    W -->|Orders API /v1/orders| MP

    B["Telegram Bot Service (stateless)"] <-->|API REST v1 + X-API-Key + Idempotency-Key| W
    B <-->|Sessões TTL + Fila BLPOP| R
    B <-->|Long Polling / Send| TG["Telegram Bot API"]
```

### Segmentação de Redes em Produção (`docker-compose.prod.yaml`)
- **`frontend`:** apenas o **Caddy** expõe as portas públicas `80` e `443` com certificado TLS automático (Let's Encrypt).
- **`backend`:** rede privada interna isolada conectando `caddy`, `web`, `bot`, `redis` e `db` (PostgreSQL e Redis não ficam expostos à internet).

---

## Estrutura do Repositório

```text
.
├── unifood/                  # Configuração central do projeto Django (settings, urls, wsgi)
├── cantina/                  # App Django: catálogo, estoque diário, Kanban e painel da equipe
│   ├── management/commands/  # seed_cardapio (carga inicial idempotente)
│   └── tests/                # Suíte modularizada (Kanban, validadores, Admin, paginação, i18n, permissões)
├── clientes/                 # App Django: clientes, canais, carrinho de sessão, pedidos e pagamentos
│   ├── services/             # Camada de domínio/adaptadores do Core (pedidos, eventos Redis, Mercado Pago)
│   └── tests/                # Suíte modularizada (models, serviços, e-mail/auth, carrinho, Pix, pedidos)
├── api/                      # App Django: API REST v1 interna + webhooks externos
│   ├── auth.py               # Autenticação via X-API-Key
│   ├── idempotency.py        # Lock atômico (SET NX EX) e replay cache no Redis para Idempotency-Key
│   ├── serializers.py        # Validação de payload e serialização JSON
│   ├── views.py              # Endpoints internos (/cardapio, /clientes, /pedidos) e /health
│   └── webhooks.py           # Webhook público do Mercado Pago com validação HMAC x-signature
├── services/                 # Microsserviços independentes (containers próprios, fora do processo Django)
│   └── telegram_bot/         # Bot Telegram (api_client, sessions Redis, event_consumer, formatters, handlers, tests)
├── templates/                # Templates globais (base.html, includes/, auth_base, login, reset de senha e e-mail HTML)
├── locale/                   # Catálogos de tradução GNU gettext (i18n PT-BR / EN)
├── docker-compose.yaml       # Stack local de desenvolvimento (Web, Bot, PostgreSQL, Redis, PgAdmin)
├── docker-compose.prod.yaml  # Stack de produção IaaS (Caddy HTTPS, Gunicorn, Bot, PostgreSQL, Redis)
├── Caddyfile                 # Proxy reverso e TLS automático
└── .github/workflows/        # CI (testes Core + Bot) e CD (deploy SSH na VM Azure)
```

> **Nota de arquitetura:** `services/` na raiz contém **microsserviços independentes** executados em containers separados (ex.: `services/telegram_bot/`), enquanto `clientes/services/` é a **camada de serviços de domínio e adaptadores externos** dentro do Core Django.

---

## Modelagem de Dados (8 Modelos)

| App | Model | Papel |
| :--- | :--- | :--- |
| `cantina` | `Categoria` | Agrupamento de itens do cardápio (Salgados, Bebidas, Doces, Refeições) |
| `cantina` | `Produto` | Produto com preço validado (`>= 0.01`) vinculado a uma categoria |
| `cantina` | `EstoqueDiario` | Saldo disponível por produto/dia (`>= 0`), decrementado atomicamente no pedido |
| `clientes` | `Cliente` | Dados do estudante (nome, CPF único validado, e-mail, vínculo opcional com `auth.User`) |
| `clientes` | `CanalCliente` | Vínculo de canais externos (`telegram`, `whatsapp`) por `(canal, identificador)` |
| `clientes` | `Pedido` | Pedido com código de retirada (`A104`), status Kanban e timestamps |
| `clientes` | `ItemPedido` | Itens e quantidades associados a um pedido |
| `clientes` | `Pagamento` | Método (`PIX` / `Balcão`), status, `external_id`, `qr_code`, `qr_code_base64`, expiração e confirmação |

---

## API REST v1 e Padrões de Sistemas Distribuídos

| Método | Rota | Autenticação | Descrição |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health/` | Pública | Verifica conectividade com PostgreSQL e Redis (`200 ok` / `503 degraded`) |
| `GET` | `/api/v1/cardapio/` | `X-API-Key` | Lista categorias e produtos com saldo em estoque |
| `GET` | `/api/v1/clientes/por-canal/` | `X-API-Key` | Resolve cliente por `canal` + `identificador` (ex.: `chat_id` do Telegram) |
| `POST` | `/api/v1/clientes/vincular-canal/` | `X-API-Key` | Vincula CPF existente a um canal externo |
| `POST` | `/api/v1/clientes/` | `X-API-Key` | Cria novo cliente e vincula canal atomicamente |
| `POST` | `/api/v1/pedidos/` | `X-API-Key` | Cria pedido com baixa atômica de estoque, suporte a `Idempotency-Key` e geração opcional de Pix |
| `GET` | `/api/v1/clientes/<id>/pedidos/` | `X-API-Key` | Lista últimos pedidos do cliente |
| `POST` | `/api/v1/webhooks/mercadopago/` | HMAC `x-signature` | Recebe notificações do Mercado Pago, reconsulta na origem e confirma pagamento de forma idempotente |

### Garantias Distribuídas Implementadas
- **Idempotência de pedidos (`Idempotency-Key`):** `POST /api/v1/pedidos/` adquire um lock atômico no Redis (`SET ... NX EX 30`) e armazena o resultado bem-sucedido por 10 minutos (`IDEMPOTENCY_TTL_SECONDS`). Cliques duplos ou retentativas de rede recebem o mesmo pedido com `Idempotency-Replayed: true` sem duplicar pedidos nem descontar estoque duas vezes.
- **Bot Telegram *stateless*:** estado conversacional e carrinho ficam no Redis (`unifood:bot:sessao:<chat_id>`) com TTL renovável de 2h (`BOT_SESSION_TTL`), sobrevivendo a reinícios/deploys do container.
- **Mensageria assíncrona:** mudanças de status no Kanban (`pedido.status_alterado`) e confirmações de pagamento (`pagamento.confirmado`) são enfileiradas via `RPUSH` no Redis (com persistência AOF) e consumidas via `BLPOP` pelo serviço do bot.
- **Segurança em webhooks:** validação HMAC-SHA256 do header `x-signature` somada à consulta na origem (`GET /v1/orders/{id}`) antes de atualizar o banco sob `select_for_update()`.

---

## Como Rodar Localmente com Docker (Recomendado)

### Pré-requisitos
- [Docker](https://docs.docker.com/get-docker/) e Docker Compose
- Git

### Passo a passo
1. **Clonar o repositório e criar o `.env` local:**
   ```bash
   git clone https://github.com/joao-vitor01/UniFood-SD.git
   cd UniFood-SD
   cp .env.example .env
   ```
   *(Opcional: preencha `TELEGRAM_BOT_TOKEN`, `EMAIL_HOST` ou `MERCADOPAGO_ACCESS_TOKEN` no `.env`. Sem eles, o sistema roda normalmente com e-mails no console e pedidos sem cobrança externa.)*

2. **Subir todos os serviços (`web`, `bot`, `db`, `redis`, `pgadmin`):**
   ```bash
   docker compose up -d --build
   ```

3. **Aplicar migrações, popular cardápio inicial e criar superusuário (primeira execução):**
   ```bash
   docker compose exec web python manage.py migrate
   docker compose exec web python manage.py seed_cardapio
   docker compose exec web python manage.py createsuperuser
   ```

4. **Acessar localmente:**
   - **Aplicação Web / Cardápio:** http://localhost:8000/cardapio/
   - **Login / Painel da Cantina:** http://localhost:8000/login/
   - **Django Admin:** http://localhost:8000/admin/
   - **Healthcheck API:** http://localhost:8000/api/v1/health/
   - **PgAdmin (banco PostgreSQL dev):** http://localhost:8081 (`admin@unifood.com` / `unifood`)

### Comandos úteis
```bash
# Acompanhar logs em tempo real (web e bot)
docker compose logs -f web bot

# Parar containers mantendo volumes de dados
docker compose down

# Recompilar catálogo de tradução inglês após editar locale/en/LC_MESSAGES/django.po
msgfmt --check -o locale/en/LC_MESSAGES/django.mo locale/en/LC_MESSAGES/django.po

# Popular massa de dados fictícia para demonstração local (requer faker)
docker compose exec web python popular_bd.py
```

### Validação rápida da API REST (local)
```bash
# Healthcheck público (PostgreSQL + Redis)
curl -s http://localhost:8000/api/v1/health/

# Endpoint protegido: sem X-API-Key retorna 401; com a chave dev retorna o cardápio
curl -i http://localhost:8000/api/v1/cardapio/
curl -s -H "X-API-Key: unifood-dev-api-key" http://localhost:8000/api/v1/cardapio/
```

---

## Testes Automatizados

O projeto possui **84 testes automatizados** divididos entre o Core Django (73) e o serviço independente do Bot Telegram (11):

```bash
# Core Django (checks + verificação de migrações + 73 testes)
docker compose run --rm --no-deps -e DATABASE_URL= web sh -c \
  "python manage.py check && python manage.py makemigrations --check --dry-run && python manage.py test -v 1"

# Serviço Bot Telegram (11 testes: handlers, consumidor Redis e sessões com TTL)
docker compose run --rm --no-deps bot python -m unittest discover -s tests -v
```

---

## Deploy IaaS (Azure) e CI/CD

- **CI (`.github/workflows/ci.yml`):** executa automaticamente checks do Django, validação de migrações e todas as suítes de testes do Core e do Bot em todo `push` ou `pull_request` para `develop` e `main`.
- **CD (`.github/workflows/deploy.yml`):** a cada merge na `main`, valida os testes, conecta via SSH à VM Ubuntu na Azure (`vm-unifood`), atualiza o repositório, executa `docker compose -f docker-compose.prod.yaml up -d --build` (o `entrypoint.sh` aplica migrações, `collectstatic` e `seed_cardapio` idempotente automaticamente) e executa smoke test HTTPS em `/api/v1/health/`.
- **Fluxo de branches:** desenvolvimento e integrações na `develop`; entregas para produção exclusivamente via Pull Request `develop` → `main`.

### Comandos de operação da stack de produção
```bash
# Subir ou atualizar todos os serviços com TLS (Caddy) e redes isoladas
docker compose -f docker-compose.prod.yaml up -d --build --wait

# Verificar saúde dos containers e logs em tempo real
docker compose -f docker-compose.prod.yaml ps
docker compose -f docker-compose.prod.yaml logs -f --tail=30 web bot

# Inspecionar isolamento de redes (frontend: apenas Caddy; backend: serviços internos)
docker network inspect unifood_frontend --format '{{range .Containers}}{{.Name}} {{end}}'
docker network inspect unifood_backend --format '{{range .Containers}}{{.Name}} {{end}}'
```
