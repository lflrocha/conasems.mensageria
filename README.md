
# Conasems Mensageria

Sistema de gerenciamento e envio de mensagens institucionais
do Conselho Nacional de Secretarias Municipais de Saúde
(Conasems), integrado à WhatsApp Business Cloud API da Meta.

O projeto tem como objetivo disponibilizar uma infraestrutura
centralizada para comunicação com alunos, profissionais de
saúde, gestores municipais e outros públicos do Conasems.

A solução contempla notificações educacionais, acompanhamento
de mensagens, gerenciamento de contatos, controle de
consentimento e, futuramente, campanhas de comunicação em lote.

---

## 1. Funcionalidades

### Implementadas

- Integração com a WhatsApp Business Cloud API.
- Envio de mensagens de texto.
- Envio de mensagens utilizando templates.
- Consulta de templates cadastrados na Meta.
- Verificação de aprovação dos templates.
- Sincronização periódica dos templates.
- Recebimento de webhooks.
- Validação do token de verificação do webhook.
- Validação criptográfica da assinatura dos eventos.
- Armazenamento dos eventos brutos.
- Processamento assíncrono dos eventos.
- Prevenção de duplicidade de eventos.
- Registro das mensagens enviadas e recebidas.
- Acompanhamento dos status de entrega e leitura.
- Registro de falhas de envio.
- Histórico de alterações dos status das mensagens.
- Cadastro automático de contatos.
- Importação de contatos por CSV.
- Simulação de importação.
- Normalização e validação de telefones.
- Pesquisa e listagem de contatos.
- Controle de opt-in e opt-out.
- Histórico de consentimentos.
- Separação entre telefone e WhatsApp ID.
- Resolução de identidade por aliases.
- Unificação administrativa de contatos duplicados.
- Serviços systemd.
- Diagnóstico operacional por linha de comando.

O envio utilizando templates está implementado, mas sua
validação completa depende da aprovação dos modelos pela Meta.

### Em desenvolvimento

- Cancelamento automático de notificações pelo WhatsApp.
- Tratamento administrativo de conflitos de identidade.
- Gerenciamento de campanhas.
- Segmentação dos destinatários.
- Personalização de variáveis dos templates.
- Fila de disparos.
- Agendamento de campanhas.
- Controle de velocidade de envio.
- Tratamento de retentativas.
- Prevenção de disparos duplicados.
- Controle de custos.
- Dashboard de acompanhamento.
- Interface administrativa integrada ao Plone.
- Relatórios e exportação de dados.
- Controle de acesso e auditoria.

---

## 2. Tecnologias

- Python 3
- Flask
- Gunicorn
- SQLite
- Requests
- Python Dotenv
- Phonenumbers
- Nginx
- Systemd
- WhatsApp Business Cloud API

O projeto utiliza uma arquitetura modular, com separação
entre comunicação com a API, persistência, processamento
de eventos e regras de negócio.

A compatibilidade com Python 3.8 é um objetivo do projeto,
especialmente para futura integração com Plone 5.2.

---

## 3. Arquitetura

```mermaid
flowchart TD
    M[Meta WhatsApp Cloud API]
    N[Nginx HTTPS]
    G[Gunicorn]
    F[Flask Webhooks]
    E[Eventos brutos]
    W[Worker de eventos]
    D[(SQLite)]
    S[Sender Service]
    C[Contact Service]
    I[Identity Service]
    T[Template Service]
    P[Timer systemd]

    M --> N
    N --> G
    G --> F
    F --> E
    E --> D
    D --> W
    W --> D
    S --> M
    S --> D
    C --> I
    S --> I
    W --> I
    I --> D
    P --> T
    T --> M
    T --> D
```

### Recebimento de mensagens

1. A Meta envia um evento ao webhook.
2. O Nginx encaminha a requisição ao Gunicorn.
3. A aplicação Flask valida a assinatura.
4. O evento bruto é armazenado no SQLite.
5. O webhook responde à Meta.
6. O worker identifica os eventos pendentes.
7. Os contatos e mensagens são registrados.
8. O evento é marcado como processado.

### Envio de mensagens

1. O Sender Service recebe uma solicitação.
2. A biblioteca WhatsApp realiza a chamada à Meta.
3. A Meta retorna o identificador da mensagem.
4. O Sender Service registra a mensagem no banco.
5. O webhook recebe atualizações de status.
6. O worker atualiza a situação da mensagem.

---

## 4. Estrutura do projeto

```text
conasems.mensageria/
├── README.md
├── setup.py
├── .env.example
├── .gitignore
├── deploy/
│   ├── systemd/
│   └── nginx/
├── data/
├── imports/
├── scripts/
│   ├── init_db.py
│   ├── teste.py
│   ├── listar_eventos.py
│   ├── processar_eventos.py
│   ├── listar_mensagens.py
│   ├── listar_templates.py
│   ├── listar_templates_local.py
│   ├── sincronizar_templates.py
│   ├── enviar_mensagem.py
│   ├── enviar_template.py
│   ├── importar_contatos.py
│   ├── listar_contatos.py
│   ├── consentimento.py
│   ├── migrar_contatos.py
│   ├── unificar_contatos.py
│   └── status.py
└── src/
    └── conasems/
        └── mensageria/
            ├── config.py
            ├── database.py
            ├── exceptions.py
            ├── storage.py
            ├── templates.py
            ├── whatsapp.py
            ├── webhooks.py
            ├── worker.py
            └── services/
                ├── contacts.py
                ├── events.py
                ├── identity.py
                ├── sender.py
                └── templates.py
```

Os diretórios data e imports são locais e não devem ser
versionados no Git.

---

## 5. Pré-requisitos

- Servidor Linux com systemd.
- Python 3 e suporte a ambientes virtuais.
- Git.
- Nginx.
- Domínio ou subdomínio com HTTPS.
- Aplicativo cadastrado na Meta.
- Conta WhatsApp Business (WABA).
- Número de telefone registrado na Meta.
- Token de acesso com as permissões necessárias.

Os exemplos de instalação utilizam Debian ou Ubuntu.

```bash
apt update

apt install -y \
    python3 \
    python3-venv \
    python3-pip \
    git \
    nginx \
    sqlite3 \
    curl
```

---

## 6. Instalação

### 6.1. Criar usuário de serviço

```bash
id mensageria >/dev/null 2>&1 || \
    useradd \
        --system \
        --user-group \
        --home-dir /opt/conasems.mensageria \
        --no-create-home \
        --shell /usr/sbin/nologin \
        mensageria
```

### 6.2. Clonar o repositório

```bash
cd /opt

git clone \
    git@github.com:lflrocha/conasems.mensageria.git

cd conasems.mensageria
```

O acesso ao repositório privado deve estar configurado
previamente por uma credencial autorizada.

### 6.3. Criar ambiente virtual

```bash
python3 -m venv venv

source venv/bin/activate

pip install --upgrade pip

pip install -e .
```

### 6.4. Criar diretórios locais

```bash
mkdir -p data imports

chown mensageria:mensageria data imports

chmod 700 data imports
```

### 6.5. Configurar variáveis de ambiente

```bash
cp .env.example .env

vim .env
```

Após preencher as configurações:

```bash
chown mensageria:mensageria .env

chmod 600 .env
```

O usuário mensageria precisa ter acesso de leitura ao
código-fonte e ao ambiente virtual.

O usuário de serviço deve possuir acesso de escrita
somente aos diretórios de dados necessários.

### 6.6. Inicializar o banco

```bash
sudo -u mensageria venv/bin/python \
    scripts/init_db.py
```

### 6.7. Verificar a instalação

```bash
venv/bin/python -m compileall -q src scripts

sudo -u mensageria venv/bin/python \
    scripts/status.py
```

---

## 7. Configuração da Meta

O projeto utiliza a WhatsApp Business Cloud API.

São necessárias as seguintes configurações:

- Aplicativo na plataforma Meta for Developers.
- Portfólio empresarial.
- WhatsApp Business Account (WABA).
- Número de telefone empresarial.
- Usuário do sistema.
- Token de acesso.
- Permissões de gerenciamento e envio.
- Configuração de webhooks.

Permissões utilizadas pela integração:

- whatsapp_business_management
- whatsapp_business_messaging

A configuração do usuário do sistema e seus ativos deve
ser realizada no ambiente empresarial da Meta.

Os identificadores e credenciais devem ser armazenados
exclusivamente no arquivo .env.

---

## 8. Variáveis de ambiente

| Variável | Descrição |
|---|---|
| META_API_VERSION | Versão da Graph API |
| META_ACCESS_TOKEN | Token de acesso |
| META_PHONE_NUMBER_ID | Identificador do número |
| META_BUSINESS_ID | Identificador empresarial |
| META_APP_ID | Identificador do aplicativo |
| META_WABA_ID | Identificador da conta WhatsApp Business |
| META_APP_SECRET | Chave secreta do aplicativo |
| META_WEBHOOK_VERIFY_TOKEN | Token de verificação do webhook |
| MENSAGERIA_DB_PATH | Caminho do banco SQLite |
| MENSAGERIA_WORKER_INTERVAL | Intervalo do worker em segundos |
| MENSAGERIA_WORKER_BATCH_SIZE | Quantidade de eventos por lote |

Exemplo:

```ini
META_API_VERSION=v25.0
META_ACCESS_TOKEN=
META_PHONE_NUMBER_ID=
META_BUSINESS_ID=
META_APP_ID=
META_WABA_ID=
META_APP_SECRET=
META_WEBHOOK_VERIFY_TOKEN=

MENSAGERIA_DB_PATH=./data/mensageria.db

MENSAGERIA_WORKER_INTERVAL=2
MENSAGERIA_WORKER_BATCH_SIZE=100
```

A versão da API deverá ser revisada periodicamente,
considerando o ciclo de suporte da Meta.

---

## 9. Implantação em produção

Diretório padrão:

```text
/opt/conasems.mensageria
```

Usuário de serviço:

```text
mensageria
```

Endereço público da aplicação:

```text
https://conasemsmensageria.lflr.com.br
```

Endereço interno do Gunicorn:

```text
127.0.0.1:8091
```

O Gunicorn não deve ser exposto diretamente à internet.

A aplicação utiliza o Nginx como proxy reverso.

---

## 10. Serviços systemd

Os arquivos de configuração estão disponíveis em:

```text
deploy/systemd/
```

### Serviços

| Unidade | Finalidade |
|---|---|
| conasems-mensageria.service | Aplicação HTTP e webhooks |
| conasems-mensageria-worker.service | Processamento de eventos |
| conasems-mensageria-templates.service | Sincronização dos templates |
| conasems-mensageria-templates.timer | Agendamento da sincronização |

### 10.1. Instalação

Revise os arquivos antes de instalá-los, especialmente
os caminhos e configurações do ambiente virtual.

```bash
install -m 644 \
    deploy/systemd/*.service \
    /etc/systemd/system/

install -m 644 \
    deploy/systemd/*.timer \
    /etc/systemd/system/

systemctl daemon-reload
```

### 10.2. Habilitar aplicação

```bash
systemctl enable --now conasems-mensageria
```

### 10.3. Habilitar worker

```bash
systemctl enable --now conasems-mensageria-worker
```

### 10.4. Habilitar sincronização de templates

```bash
systemctl enable --now \
    conasems-mensageria-templates.timer
```

O timer está configurado para executar a sincronização
periodicamente, em intervalos de cinco minutos.

### 10.5. Verificar serviços

```bash
systemctl status conasems-mensageria --no-pager

systemctl status \
    conasems-mensageria-worker --no-pager

systemctl list-timers --all | grep conasems
```

### 10.6. Reiniciar serviços

```bash
systemctl restart conasems-mensageria

systemctl restart conasems-mensageria-worker
```

### 10.7. Sincronizar templates imediatamente

```bash
systemctl start \
    conasems-mensageria-templates.service
```

---

## 11. Configuração do Nginx

O modelo de configuração está em:

```text
deploy/nginx/conasems-mensageria.conf
```

Em servidores que utilizam sites-available:

```bash
install -m 644 \
    deploy/nginx/conasems-mensageria.conf \
    /etc/nginx/sites-available/conasems-mensageria
```

Habilite o site:

```bash
ln -s \
    /etc/nginx/sites-available/conasems-mensageria \
    /etc/nginx/sites-enabled/conasems-mensageria
```

Em uma nova instalação, ajuste o domínio e os caminhos
dos certificados HTTPS antes de habilitar o site.

Valide a configuração:

```bash
nginx -t
```

Após validação:

```bash
systemctl reload nginx
```

O backend deve apontar para:

```text
http://127.0.0.1:8091
```

---

## 12. Webhooks

Endpoint de produção:

```text
https://conasemsmensageria.lflr.com.br/webhook/whatsapp
```

### GET /webhook/whatsapp

Utilizado pela Meta para verificar o endpoint.

Parâmetros:

- hub.mode
- hub.verify_token
- hub.challenge

O token recebido é comparado com o valor configurado
em META_WEBHOOK_VERIFY_TOKEN.

Em caso de sucesso, a aplicação retorna o challenge.

### POST /webhook/whatsapp

Utilizado para recebimento de eventos.

A aplicação valida a assinatura enviada no cabeçalho:

```text
X-Hub-Signature-256
```

A assinatura é calculada utilizando HMAC SHA256,
o corpo bruto da requisição e META_APP_SECRET.

Eventos com assinatura inválida são rejeitados.

Os eventos válidos são armazenados para processamento
assíncrono pelo worker.

### Inscrição do aplicativo na WABA

Configure o aplicativo para receber os eventos da
WhatsApp Business Account.

Endpoint da Graph API:

```text
POST /{WABA_ID}/subscribed_apps
```

A inscrição pode ser consultada em:

```text
GET /{WABA_ID}/subscribed_apps
```

O token deve ser enviado no cabeçalho Authorization.

A inscrição do aplicativo é necessária para que os
eventos reais da conta sejam encaminhados ao webhook.

---

## 13. Health check

Teste local:

```bash
curl http://127.0.0.1:8091/health
```

Teste externo:

```bash
curl https://conasemsmensageria.lflr.com.br/health
```

Resposta esperada:

```json
{"status":"ok"}
```

O health check indica que a aplicação HTTP está
respondendo, mas não substitui a verificação do worker,
do banco de dados e da integração com a Meta.

---

## 14. Banco de dados

O projeto utiliza SQLite com WAL.

Arquivo padrão:

```text
data/mensageria.db
```

### Tabelas

| Tabela | Finalidade |
|---|---|
| webhook_events | Eventos brutos recebidos |
| contacts | Cadastro dos contatos |
| contact_aliases | Identificadores alternativos |
| contact_consents | Histórico de consentimentos |
| messages | Mensagens enviadas e recebidas |
| message_status | Histórico dos status |
| templates | Templates sincronizados da Meta |

### Relacionamentos

```mermaid
erDiagram
    CONTACTS ||--o{ CONTACT_ALIASES : possui
    CONTACTS ||--o{ CONTACT_CONSENTS : possui
    CONTACTS ||--o{ MESSAGES : possui
    MESSAGES ||--o{ MESSAGE_STATUS : possui
```

O banco de dados não deve ser armazenado no Git.

---

## 15. Processamento de eventos

O worker executa continuamente e consulta os eventos
pendentes no banco de dados.

Configuração padrão:

- Intervalo: 2 segundos.
- Tamanho do lote: 100 eventos.

Eventos processados recebem uma data de processamento.

Eventos com erro recebem uma descrição da falha e não
são selecionados automaticamente nos lotes seguintes.

A análise e reexecução de eventos com erro devem ser
realizadas de forma controlada.

### Listar eventos

```bash
venv/bin/python scripts/listar_eventos.py
```

### Consultar eventos em JSON

```bash
venv/bin/python scripts/listar_eventos.py --json
```

O resultado pode conter dados pessoais.

### Processar eventos manualmente

Preferencialmente interrompa o worker antes de
executar um processamento administrativo manual.

```bash
systemctl stop conasems-mensageria-worker

sudo -u mensageria venv/bin/python \
    scripts/processar_eventos.py --limit 100

systemctl start conasems-mensageria-worker
```

---

## 16. Gerenciamento de contatos

### Listar contatos

```bash
venv/bin/python scripts/listar_contatos.py
```

### Pesquisar por nome

```bash
venv/bin/python scripts/listar_contatos.py \
    --search "Nome"
```

### Pesquisar por telefone

```bash
venv/bin/python scripts/listar_contatos.py \
    --search 6199999
```

### Listar contatos autorizados

```bash
venv/bin/python scripts/listar_contatos.py --opt-in
```

### Listar contatos sem autorização

```bash
venv/bin/python scripts/listar_contatos.py --sem-opt-in
```

### Paginação

```bash
venv/bin/python scripts/listar_contatos.py \
    --limit 100 \
    --offset 0
```

---

## 17. Importação de contatos

Os arquivos devem estar no formato CSV, codificados
em UTF-8.

Colunas:

- nome
- telefone

A coluna telefone é obrigatória.

Exemplo:

```csv
nome;telefone
Aluno Exemplo;+55 61 99999-9999
Outro Aluno;+55 11 98888-8888
```

Os telefones acima são apenas exemplos de formatação.

O importador aceita os seguintes separadores:

- Ponto e vírgula.
- Vírgula.
- Tabulação.

Os telefones são normalizados e validados utilizando
a biblioteca phonenumbers.

A validação não garante que o número esteja ativo
ou cadastrado no WhatsApp.

### Simular importação

```bash
sudo -u mensageria venv/bin/python \
    scripts/importar_contatos.py \
    imports/contatos.csv \
    --dry-run
```

### Realizar importação

```bash
sudo -u mensageria venv/bin/python \
    scripts/importar_contatos.py \
    imports/contatos.csv
```

A importação informa:

- Total de registros.
- Novos contatos.
- Contatos atualizados.
- Duplicidades.
- Telefones inválidos.

Importar um contato não concede autorização para envio
de mensagens.

O consentimento existente é preservado.

---

## 18. Consentimento

O sistema mantém o estado atual de autorização e o
histórico de alterações de cada contato.

O consentimento deve possuir uma origem identificável.

O opt-in exige o registro de uma evidência.

### Registrar autorização

Substitua TELEFONE pelo número do destinatário.

```bash
sudo -u mensageria venv/bin/python \
    scripts/consentimento.py \
    TELEFONE \
    opt-in \
    --source "formulario_inscricao" \
    --evidence "Referencia da autorizacao registrada"
```

A evidência deve corresponder a uma autorização real.

### Registrar cancelamento

```bash
sudo -u mensageria venv/bin/python \
    scripts/consentimento.py \
    TELEFONE \
    opt-out \
    --source "solicitacao_titular"
```

### Consultar autorizados

```bash
venv/bin/python scripts/listar_contatos.py --opt-in
```

O cancelamento automático por mensagens recebidas
ainda não está implementado.

A aplicação de envio em lote deverá verificar o
consentimento imediatamente antes de cada disparo.

---

## 19. Identidade dos contatos

A aplicação diferencia dois identificadores:

- phone: telefone normalizado para envio.
- wa_id: identificador utilizado pelo WhatsApp.

Em determinados casos, especialmente envolvendo
números brasileiros, o telefone informado pode ser
diferente do identificador retornado pela Meta.

A tabela contact_aliases associa diferentes
identificadores a um mesmo contato.

### Regras

- Não remover automaticamente o nono dígito.
- Não unificar contatos apenas pela semelhança
  entre os números.
- Utilizar associações previamente confirmadas.
- Preservar o histórico de mensagens.
- Preservar o histórico de consentimentos.
- Sinalizar conflitos de identidade.

Contatos importados ainda podem possuir um wa_id
provisório, até que exista confirmação pela Meta.

---

## 20. Migração da estrutura de contatos

Esta migração se destina a instalações antigas,
anteriores à introdução da coluna phone e da
tabela contact_aliases.

Em instalações novas, a estrutura deve ser criada
pelo script de inicialização do banco.

Antes de executar:

1. Realize backup.
2. Interrompa o worker.
3. Suspenda envios e importações administrativas.

```bash
systemctl stop conasems-mensageria-worker

sudo -u mensageria venv/bin/python \
    scripts/migrar_contatos.py
```

Após a migração, garanta que os serviços utilizem
a resolução de identidade por aliases.

Valide a aplicação e reinicie os serviços.

```bash
systemctl restart conasems-mensageria

systemctl start conasems-mensageria-worker
```

---

## 21. Unificação de contatos

O script de unificação permite corrigir contatos
duplicados mediante confirmação de identidade.

A operação preserva:

- Mensagens.
- Histórico de consentimentos.
- Aliases.
- Identificador interno principal.

O consentimento resultante considera a autorização
ou revogação explícita mais recente.

### Simulação

```bash
sudo -u mensageria venv/bin/python \
    scripts/unificar_contatos.py \
    ID_PRINCIPAL ID_DUPLICADO \
    --phone TELEFONE \
    --wa-id WHATSAPP_ID
```

### Aplicação definitiva

Após validar a simulação e realizar backup:

```bash
sudo -u mensageria venv/bin/python \
    scripts/unificar_contatos.py \
    ID_PRINCIPAL ID_DUPLICADO \
    --phone TELEFONE \
    --wa-id WHATSAPP_ID \
    --apply
```

A execução deve ocorrer sem operações concorrentes
de envio, importação ou processamento de eventos.

Não executar unificações sem confirmar que os dois
registros pertencem ao mesmo destinatário.

---

## 22. Gerenciamento de templates

### Consultar templates diretamente na Meta

```bash
venv/bin/python scripts/listar_templates.py
```

### Sincronizar com o banco local

```bash
sudo -u mensageria venv/bin/python \
    scripts/sincronizar_templates.py
```

### Consultar templates locais

```bash
venv/bin/python scripts/listar_templates_local.py
```

### Consultar aprovados

```bash
venv/bin/python scripts/listar_templates_local.py \
    --status APPROVED
```

### Consultar templates de utilidade

```bash
venv/bin/python scripts/listar_templates_local.py \
    --category UTILITY
```

### Consultar aprovados de utilidade

```bash
venv/bin/python scripts/listar_templates_local.py \
    --status APPROVED \
    --category UTILITY
```

A sincronização automática é realizada pelo timer
do systemd.

O Sender Service mantém a validação do template
diretamente na Meta antes do envio.

A base local funciona como cache administrativo.

### Templates cadastrados durante o desenvolvimento

| Template | Finalidade |
|---|---|
| lembrete_curso_nao_iniciado | Lembrete para iniciar curso |
| lembrete_inicio_curso | Notificação de início de curso |
| nova_aula_disponivel | Notificação de nova aula |

A aprovação e a categoria devem ser verificadas
diretamente na Meta antes da utilização.

---

## 23. Envio de mensagens

### Texto livre

```bash
sudo -u mensageria venv/bin/python \
    scripts/enviar_mensagem.py \
    TELEFONE \
    "Mensagem de teste"
```

Mensagens de texto livre devem respeitar a janela
de atendimento do WhatsApp.

O envio administrativo não deve ser utilizado
para realizar disparos em massa.

A autorização do destinatário deve ser respeitada.

### Envio de templates

```bash
sudo -u mensageria venv/bin/python \
    scripts/enviar_template.py \
    TELEFONE \
    nova_aula_disponivel \
    "Nome do aluno" \
    "Nome do curso" \
    "Nome da aula"
```

O exemplo pressupõe que o template tenha sido aprovado
com três parâmetros no corpo.

A quantidade, a ordem e o tipo dos parâmetros devem
corresponder ao template efetivamente aprovado.

O idioma padrão é pt_BR.

### Informar idioma explicitamente

```bash
sudo -u mensageria venv/bin/python \
    scripts/enviar_template.py \
    TELEFONE \
    NOME_TEMPLATE \
    --language pt_BR
```

Acrescente os parâmetros exigidos pelo template.

---

## 24. Status das mensagens

| Status | Descrição |
|---|---|
| pending | Registro pendente |
| accepted | Solicitação aceita pela API |
| sent | Mensagem enviada |
| delivered | Mensagem entregue |
| read | Mensagem lida |
| failed | Falha de envio ou entrega |

A aceitação pela API não garante a entrega.

As atualizações são recebidas pelo webhook e
processadas pelo worker.

O histórico das alterações é armazenado na tabela
message_status.

### Listar mensagens

```bash
venv/bin/python scripts/listar_mensagens.py
```

### Limitar quantidade

```bash
venv/bin/python scripts/listar_mensagens.py --limit 50
```

---

## 25. Diagnóstico operacional

```bash
venv/bin/python scripts/status.py
```

O script apresenta:

- Eventos recebidos.
- Eventos processados.
- Eventos pendentes.
- Eventos com erro.
- Contatos cadastrados.
- Contatos autorizados.
- Mensagens recebidas.
- Mensagens de saída.
- Mensagens entregues.
- Mensagens lidas.
- Mensagens com falha.

Em operação normal, espera-se que os eventos pendentes
sejam processados continuamente e que não existam erros
de processamento.

Falhas de entrega de mensagens não representam,
necessariamente, falhas da infraestrutura.

---

## 26. Logs

### Aplicação HTTP

```bash
journalctl -u conasems-mensageria -n 100
```

### Acompanhar aplicação em tempo real

```bash
journalctl -u conasems-mensageria -f
```

### Worker

```bash
journalctl \
    -u conasems-mensageria-worker \
    -n 100
```

### Acompanhar worker em tempo real

```bash
journalctl \
    -u conasems-mensageria-worker \
    -f
```

### Sincronização dos templates

```bash
journalctl \
    -u conasems-mensageria-templates \
    -n 100
```

### Logs desde o último boot

```bash
journalctl -b -u conasems-mensageria
```

---

## 27. Backup do banco de dados

O banco utiliza SQLite com WAL.

Não é recomendado copiar apenas o arquivo principal
enquanto a aplicação estiver escrevendo no banco.

Utilize o mecanismo de backup do SQLite.

```bash
cd /opt/conasems.mensageria

sudo -u mensageria venv/bin/python - <<'PY'
import os
import sqlite3

from datetime import datetime
from conasems.mensageria.storage import get_connection

os.umask(0o077)

filename = (
    "data/backup_"
    + datetime.now().strftime("%Y%m%d_%H%M%S")
    + ".db"
)

source = get_connection()
backup = sqlite3.connect(filename)

try:
    source.backup(backup)
    print("Backup realizado:", filename)
finally:
    backup.close()
    source.close()
PY
```

Os backups devem ser armazenados em ambiente protegido,
com política de retenção e acesso restrito.

### Verificar integridade

```bash
sqlite3 data/mensageria.db "PRAGMA integrity_check;"
```

Resultado esperado:

```text
ok
```

A restauração deve ser realizada com os serviços
interrompidos, utilizando um backup validado e
preservando uma cópia do banco anterior.

---

## 28. Consultas administrativas

### Consultar mensagens com falha

```sql
SELECT
    m.id,
    c.phone,
    m.message_type,
    m.status,
    s.error_code,
    s.error_message,
    s.event_at
FROM messages m
JOIN contacts c
    ON c.id = m.contact_id
JOIN message_status s
    ON s.message_id = m.id
WHERE s.status = 'failed'
ORDER BY s.event_at DESC;
```

### Consultar aliases

```sql
SELECT
    c.id,
    c.name,
    c.phone,
    c.wa_id,
    a.alias,
    a.source
FROM contacts c
JOIN contact_aliases a
    ON a.contact_id = c.id
ORDER BY c.id, a.alias;
```

### Consultar consentimentos

```sql
SELECT
    c.id,
    c.name,
    c.phone,
    cc.action,
    cc.source,
    cc.created_at
FROM contact_consents cc
JOIN contacts c
    ON c.id = cc.contact_id
ORDER BY cc.created_at DESC;
```

Execute consultas administrativas preferencialmente
em modo somente leitura.

```bash
sqlite3 -readonly data/mensageria.db
```

---

## 29. Solução de problemas

### Permission denied

Verifique se o usuário mensageria possui acesso aos
arquivos Python e aos diretórios do projeto.

Arquivos de código podem utilizar permissão 644.

Diretórios de código podem utilizar permissão 755.

```bash
find src scripts -type f -name "*.py" \
    -exec chmod 644 {} \;

find src scripts -type d \
    -exec chmod 755 {} \;
```

Não altere as permissões de .env, data e imports
para acesso público.

### Porta em utilização

Verifique a porta 8091:

```bash
ss -lntp | grep 8091
```

Caso a porta seja alterada, atualize também o Nginx
e o serviço systemd.

### Erro de control socket do Gunicorn

A configuração de produção utiliza:

```text
--no-control-socket
```

Essa configuração foi adotada para resolver um
problema de permissão do socket administrativo na
versão instalada durante o desenvolvimento.

### Webhook não recebe eventos reais

Verifique:

- Domínio e HTTPS.
- Configuração do Nginx.
- Aplicação HTTP.
- Token de verificação.
- App Secret.
- Inscrição do aplicativo na WABA.
- Campos de webhook configurados na Meta.

### Eventos recebidos, mas não processados

Verifique:

```bash
systemctl status conasems-mensageria-worker

journalctl -u conasems-mensageria-worker -n 100
```

### Template não aprovado

Verifique a situação diretamente na Meta:

```bash
venv/bin/python scripts/listar_templates.py
```

Templates pendentes ou rejeitados não devem ser
utilizados para disparos.

### Erro 131047 - Re-engagement message

Indica uma tentativa de envio de mensagem livre
fora da janela de atendimento permitida.

Utilize um template aprovado, quando aplicável,
ou aguarde uma nova mensagem do destinatário.

Não realizar retentativas automáticas de texto
livre enquanto a janela estiver encerrada.

### Conflito de identidade

Ocorre quando o telefone enviado e o WhatsApp ID
retornado estão associados a contatos diferentes.

A mensagem pode já ter sido aceita pela Meta.

Não reenviar automaticamente.

Investigue os registros e confirme a identidade
antes de realizar uma eventual unificação.

---

## 30. Segurança e proteção de dados

- Não versionar o arquivo .env.
- Não versionar bancos de dados.
- Não versionar listas de destinatários.
- Não versionar tokens ou chaves privadas.
- Utilizar HTTPS.
- Validar a assinatura dos webhooks.
- Executar os serviços com usuário dedicado.
- Restringir as permissões dos dados.
- Proteger e controlar o acesso aos backups.
- Evitar registrar informações pessoais em logs.
- Respeitar as solicitações de opt-out.
- Registrar a origem dos consentimentos.
- Definir políticas de retenção dos dados.
- Controlar o acesso às ferramentas administrativas.

Os tratamentos de dados pessoais devem observar
as políticas institucionais aplicáveis e a LGPD.

---

## 31. Limitações atuais

A versão atual é uma infraestrutura funcional de
mensageria, ainda em desenvolvimento.

Antes de iniciar campanhas reais em grande escala,
é necessário implementar:

- Verificação obrigatória de consentimento no envio.
- Processamento automático de solicitações de opt-out.
- Resolução administrativa de conflitos de identidade.
- Controle de concorrência e duplicidade dos disparos.
- Recuperação de falhas entre a aceitação pela Meta
  e o registro local da mensagem.
- Tratamento de respostas ambíguas da API.
- Política de retentativas por código de erro.
- Atualização de templates removidos ou desativados.
- Controle de custos e limites financeiros.
- Testes automatizados e testes de carga.

A existência de um contato no banco não representa
autorização para enviar notificações.

O cadastro de opt-in não é, nesta versão, uma barreira
obrigatória em todos os métodos de envio direto.

Não realizar disparos em massa utilizando os scripts
administrativos existentes.

---

## 32. Roadmap

### Fase 1 - Infraestrutura

- [x] Integração com a Meta.
- [x] Biblioteca Python.
- [x] Aplicação HTTP.
- [x] Webhooks.
- [x] Nginx.
- [x] Serviços systemd.

### Fase 2 - Persistência

- [x] Banco SQLite.
- [x] Armazenamento de eventos.
- [x] Worker de processamento.
- [x] Histórico de mensagens.
- [x] Histórico de status.
- [x] Sincronização de templates.

### Fase 3 - Contatos

- [x] Cadastro de contatos.
- [x] Importação CSV.
- [x] Validação de telefones.
- [x] Consentimentos.
- [x] Histórico de consentimentos.
- [x] Resolução de identidade.
- [x] Unificação administrativa.
- [ ] Cancelamento automático pelo WhatsApp.
- [ ] Gerenciamento de conflitos.

### Fase 4 - Campanhas

- [ ] Cadastro de campanhas.
- [ ] Segmentação.
- [ ] Personalização.
- [ ] Fila de envio.
- [ ] Agendamento.
- [ ] Controle de velocidade.
- [ ] Retentativas seguras.
- [ ] Prevenção de duplicidades.
- [ ] Controle financeiro.

### Fase 5 - Interface administrativa

- [ ] Integração com Plone.
- [ ] Dashboard.
- [ ] Gerenciamento de contatos.
- [ ] Gerenciamento de campanhas.
- [ ] Gerenciamento de templates.
- [ ] Relatórios.
- [ ] Exportação de dados.
- [ ] Auditoria e permissões.

---

## 33. Referências

WhatsApp Business Cloud API:

https://developers.facebook.com/docs/whatsapp/cloud-api/

Meta for Developers:

https://developers.facebook.com/

WhatsApp Business Platform:

https://business.whatsapp.com/

Flask:

https://flask.palletsprojects.com/

Gunicorn:

https://docs.gunicorn.org/

SQLite:

https://www.sqlite.org/

---

## 34. Sobre o projeto

Conasems Mensageria

Conselho Nacional de Secretarias Municipais de Saúde.

Sistema institucional de comunicação e mensageria.

Projeto em desenvolvimento.




### Gerenciamento de conflitos de identidade

O sistema registra conflitos quando o telefone informado
e o WhatsApp ID retornado pela Meta pertencem a contatos
diferentes.

Contatos com conflitos pendentes são bloqueados para
novos envios pelo Sender Service.

A resolução exige análise administrativa e confirmação
da identidade dos contatos.

Scripts disponíveis:

- scripts/listar_conflitos.py
- scripts/resolver_conflito.py
- scripts/unificar_contatos.py




## Gerenciamento de campanhas

O sistema permite cadastrar campanhas de mensageria,
associando um template e seus destinatários.

As campanhas são criadas inicialmente como rascunho.

Tabelas:

- campaigns
- campaign_recipients

Serviço:

- services/campaigns.py

Script administrativo:

- scripts/campanhas.py

Operações disponíveis:

- criar
- listar
- detalhar
- editar
- cancelar
- estatisticas

A criação de campanhas não exige aprovação imediata
do template, pois não realiza nenhum disparo.

A aprovação do template, a validação de consentimento
e a resolução de conflitos serão obrigatórias antes
da execução de uma campanha.




### Sincronizacao dos status das campanhas

Os status dos destinatarios das campanhas sao
sincronizados automaticamente com a tabela messages.

A sincronizacao ocorre:

- Durante o processamento dos webhooks.
- Ao finalizar um disparo pelo dispatcher.
- Por meio de reconciliacao administrativa.

Simular a sincronizacao de uma campanha:

    mpy scripts/sincronizar_campanhas.py \
      --campanha 1 --dry-run

Sincronizar uma campanha:

    mpy scripts/sincronizar_campanhas.py \
      --campanha 1 --confirmar

Sincronizar todas as campanhas:

    mpy scripts/sincronizar_campanhas.py --confirmar

A reconciliacao e idempotente e nao realiza
novos disparos de mensagens.

O status completed indica que o processamento
da fila foi concluido, independentemente da
confirmacao de entrega ou leitura das mensagens.





### Controle operacional de campanhas

O sistema permite pausar, retomar, cancelar
e finalizar campanhas.

Todas as operacoes exigem identificacao do
operador, justificativa e confirmacao explicita.

O controle operacional utiliza o mesmo lock
exclusivo do dispatcher e da recuperacao.

A retomada exige:

- Template aprovado pela Meta.
- Configuracao do template inalterada.
- Ausencia de resultados incertos.
- Ausencia de disparos em processamento.
- Revalidacao dos destinatarios.

O cancelamento afeta somente destinatarios
que ainda nao foram processados.

Mensagens enviadas permanecem associadas
as respectivas campanhas.

As intervencoes sao registradas na tabela
campaign_audit.

Comandos:

    mpy scripts/controlar_campanha.py --help

    mpy scripts/controlar_campanha.py historico

Testes automatizados:

    mpy scripts/testar_controle_campanhas.py




### Modulo financeiro

O sistema possui controle financeiro baseado
em tarifas configuraveis e orcamentos autorizados.

Os valores monetarios sao armazenados em
milionesimos de real, utilizando numeros
inteiros no SQLite e Decimal no Python.

O modulo permite:

- Cadastro de tarifas por categoria e vigencia.
- Estimativas financeiras de campanhas.
- Orcamento mensal da plataforma.
- Orcamento individual por campanha.
- Consulta de valores comprometidos e disponiveis.
- Auditoria de alteracoes financeiras.

Comandos administrativos:

    mpy scripts/financeiro.py --help

    mpy scripts/financeiro.py tarifas

    mpy scripts/financeiro.py orcamentos

    mpy scripts/financeiro.py historico

Testes automatizados:

    mpy scripts/testar_financeiro.py

A estimativa financeira nao autoriza diretamente
o envio de mensagens.

A reserva financeira e o bloqueio efetivo
dos disparos serao realizados pelo dispatcher
apos a integracao financeira.

As tarifas utilizadas nos testes sao ficticias.




### Reserva financeira dos disparos

Cada disparo de campanha exige autorizacao
financeira antes da chamada a API da Meta.

A reserva ocorre na mesma transacao que altera
o destinatario de queued para processing.

Sao obrigatorios:

- Tarifa vigente.
- Orcamento mensal autorizado.
- Orcamento autorizado da campanha.
- Saldo suficiente nos dois orcamentos.

Em caso de insuficiencia financeira, a campanha
e pausada e o destinatario permanece na fila.

Estados financeiros:

- reserved: valor reservado antes do envio.
- estimated: custo estimado apos aceitacao.
- uncertain: resultado financeiro desconhecido.
- released: reserva liberada antes do envio.
- confirmed: custo reconciliado.

Resultados incertos nao liberam automaticamente
o orcamento comprometido.

Consultas:

    mpy scripts/registros_financeiros.py

    mpy scripts/registros_financeiros.py --campanha 1

    mpy scripts/registros_financeiros.py --mes 2026-12

Testes:

    mpy scripts/testar_reserva_financeira.py




### Reconciliacao financeira

O sistema armazena as informacoes de tarifacao
recebidas pelos webhooks da Meta.

Os dados sao registrados na tabela message_pricing,
preservando a classificacao original dos eventos.

Classificacoes:

- billable: mensagem identificada como cobravel.
- free: mensagem identificada como gratuita.
- unknown: informacoes insuficientes.
- conflict: informacoes contraditorias.

A classificacao de cobranca nao representa a
confirmacao do valor monetario faturado.

A confirmacao de custos exige referencia de cobranca,
operador e justificativa.

Comandos:

    mpy scripts/reconciliar_financeiro.py \
      sincronizar-pricing --dry-run

    mpy scripts/reconciliar_financeiro.py \
      sincronizar-pricing --confirmar

    mpy scripts/reconciliar_financeiro.py pricing

    mpy scripts/reconciliar_financeiro.py pendencias

    mpy scripts/reconciliar_financeiro.py relatorio

Testes:

    mpy scripts/testar_reconciliacao_financeira.py







### Dispatcher continuo

O dispatcher realiza o processamento automatico
das campanhas agendadas.

O processo utiliza os servicos existentes de
validacao operacional, controle financeiro,
reserva financeira e registro de mensagens.

Configuracoes:

    MENSAGERIA_DISPATCHER_ENABLED=false
    MENSAGERIA_DISPATCHER_INTERVAL=2
    MENSAGERIA_DISPATCHER_RATE=1
    MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT=300

O dispatcher utiliza lock exclusivo durante
cada operacao de disparo.

Campanhas em andamento possuem prioridade sobre
campanhas ainda nao iniciadas.

Tentativas interrompidas bloqueiam o processamento
ate a realizacao da recuperacao administrativa.

Nao existe reenvio automatico de resultados
incertos.

Servico systemd:

    conasems-mensageria-dispatcher.service

Consulta operacional:

    mpy scripts/status_dispatcher.py

Execucao manual do processo:

    mpy -m conasems.mensageria.dispatcher

Testes:

    mpy scripts/testar_dispatcher.py

Logs:

    sudo journalctl \
      -u conasems-mensageria-dispatcher \
      -f

O servico permanece desabilitado ate a homologacao.

Nao executar o script disparar.py simultaneamente
com o dispatcher continuo.

O reinicio automatico do servico permanece
desabilitado nesta fase.


