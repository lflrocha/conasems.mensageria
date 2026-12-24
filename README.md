# Conasems Mensageria

Plataforma institucional de comunicação do Conselho Nacional de Secretarias Municipais de Saúde (Conasems), integrada à WhatsApp Business Cloud API da Meta.

O sistema centraliza campanhas de comunicação, contatos e consentimentos, atendimento, acompanhamento de entregas, indicadores, gestão financeira e relatórios. A interface administrativa é uma aplicação web própria, sem dependência do Plone.

**Versão 1.0 — homologação funcional concluída.** Em 23/12/2026 (horário de Brasília), a execução consolidada no servidor registrou 55 suítes e 213 testes aprovados, sem falhas, erros ou testes ignorados. A revisão documental, o commit e a publicação da tag de versão são etapas de fechamento; a existência desta documentação não significa que a tag já foi criada.

- Administração: <https://conasemsmensageria.lflr.com.br/admin/>
- Saúde da aplicação: <https://conasemsmensageria.lflr.com.br/health>
- Webhook: `/webhook/whatsapp`

## Sumário

1. [Funcionalidades](#1-funcionalidades)
2. [Arquitetura e tecnologia](#2-arquitetura-e-tecnologia)
3. [Instalação e configuração](#3-instalação-e-configuração)
4. [Implantação e serviços](#4-implantação-e-serviços)
5. [Campanhas e disparos](#5-campanhas-e-disparos)
6. [Contatos e entregabilidade](#6-contatos-e-entregabilidade)
7. [Atendimento](#7-atendimento)
8. [Financeiro](#8-financeiro)
9. [Analytics e relatórios](#9-analytics-e-relatórios)
10. [Usuários e segurança](#10-usuários-e-segurança)
11. [Operação e diagnóstico](#11-operação-e-diagnóstico)
12. [Banco de dados, backup e migrações](#12-banco-de-dados-backup-e-migrações)
13. [Testes automatizados](#13-testes-automatizados)
14. [Manutenção e evolução](#14-manutenção-e-evolução)

## 1. Funcionalidades

| Módulo | Recursos disponíveis |
|---|---|
| Visão geral | Indicadores consolidados de campanhas, mensagens, contatos e situação operacional |
| Campanhas | Campanha com um template e vários conjuntos de envios; importação CSV, validação, aprovação, orçamento, agendamento, pausa, retomada, cancelamento e acompanhamento |
| Operação | Dispatcher contínuo, fila, estimativa de conclusão, capacidade em janela móvel, qualidade da conta e bloqueios de segurança |
| Contatos | Cadastro, grupos, consentimentos, identificação por aliases, normalização de telefones, bloqueios e correções cadastrais |
| Templates | Sincronização com a Meta, consulta de categoria, idioma, situação e variáveis |
| Caixa de entrada | Conversas recebidas, atribuição de atendimentos, respostas rápidas, resposta condicionada à janela de atendimento e resolução |
| Mensagens | Histórico de mensagens enviadas e recebidas, status e eventos |
| Financeiro | Tarifas históricas por vigência, orçamentos, reserva, apuração e conciliação mensal |
| Analytics | Resultados consolidados, análise por campanha e conjunto, indicadores de templates e cliques da Meta |
| Relatórios | PDF executivo por campanha, exportações CSV de públicos, destinatários, resultados e qualidade da base |
| Ocorrências | Análise de falhas por grupo de erro, histórico e reprocessamento controlado, quando elegível |
| Administração | Usuários, perfis, autorização individual de respostas, auditoria e controle de acesso às exportações |

As funções estão implementadas. A disponibilidade de cada ação depende do perfil, das configurações, do estado da campanha ou do atendimento e dos controles operacionais.

## 2. Arquitetura e tecnologia

- Python 3, Flask, Jinja, Flask-Login, Werkzeug e Gunicorn.
- SQLite em modo WAL, com transações e registros de auditoria.
- Requests, python-dotenv, phonenumbers e ReportLab.
- Nginx como proxy reverso HTTPS, systemd para serviços e tarefas periódicas.
- WhatsApp Business Cloud API para comunicação com a Meta.

Utilize a versão de Python e as dependências declaradas no pacote e no ambiente virtual homologado. Não se pressupõe compatibilidade com Python 3.8 ou integração com Plone.

```mermaid
flowchart LR
    U[Equipe Conasems] --> N[Nginx HTTPS]
    M[WhatsApp Cloud API] --> N
    N --> F[Gunicorn / Flask]
    F --> A[Interface administrativa]
    F --> H[Webhook]
    A --> D[(SQLite)]
    H --> D
    D --> W[Worker de eventos]
    W --> D
    D --> Q[Dispatcher]
    Q --> M
    Q --> D
    A --> R[Serviço de respostas]
    R --> M
    R --> D
    T[Timers systemd] --> S[Sincronizações]
    S --> M
    S --> D
```

**Recebimento:** o webhook valida as requisições da Meta, armazena os eventos brutos de forma deduplicada e responde à API. O worker processa eventos pendentes, atualizando contatos, mensagens, status e dados de tarifação.

**Envio em lote:** o dispatcher seleciona destinatários elegíveis, verifica controles de operação, capacidade e financeiro, registra a tentativa e envia pela API. A confirmação de entrega e leitura chega de forma assíncrona.

**Atendimento:** as respostas são submetidas a controles próprios de identidade, prazo, perfil, atribuição e autorização. Resultados incertos exigem revisão.

### Estrutura do repositório

```text
conasems.mensageria/
├── README.md
├── scripts/                       # administração, migrações e testes
├── src/conasems/mensageria/
│   ├── admin/                     # rotas, templates HTML e arquivos estáticos
│   ├── services/                  # regras de negócio
│   ├── access_policy.py           # política de acesso
│   ├── config.py                  # configuração Meta
│   ├── database.py                # esquema principal
│   ├── *_schema.py                # esquemas complementares
│   ├── storage.py                 # persistência
│   ├── webhooks.py                # aplicação HTTP
│   ├── worker.py                  # processamento de eventos
│   ├── dispatcher.py              # processamento contínuo de disparos
│   └── whatsapp.py                # cliente da API
├── deploy/                        # modelos de implantação
├── data/                          # dados locais, fora do Git
├── imports/                       # arquivos operacionais, fora do Git
└── venv/                          # ambiente virtual local
```

## 3. Instalação e configuração

As instruções de infraestrutura descrevem o ambiente Linux/systemd já utilizado pelo projeto. Em uma instalação nova, confira os arquivos de empacotamento e de implantação do checkout antes de aplicá-los. A atualização de um sistema existente **não** exige recriar o banco nem substituir seu arquivo `.env`.

### 3.1. Pré-requisitos

Servidor Linux, Git, Python 3 com suporte a venv, Nginx, SQLite, domínio HTTPS e conta empresarial do WhatsApp com aplicativo e número registrados na Meta.

Exemplo Debian/Ubuntu:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip git nginx sqlite3 curl
```

Crie o usuário de serviço se ainda não existir:

```bash
id mensageria >/dev/null 2>&1 || sudo useradd \
  --system --user-group --home-dir /opt/conasems.mensageria \
  --no-create-home --shell /usr/sbin/nologin mensageria
```

Clone o repositório privado com credencial autorizada e instale o pacote:

```bash
cd /opt
git clone git@github.com:lflrocha/conasems.mensageria.git
cd conasems.mensageria
python3 -m venv venv
venv/bin/python -m pip install -e .
```

O checkout deve pertencer a um usuário responsável pela manutenção; o usuário de serviço precisa conseguir ler o código e executar o ambiente virtual. Ajuste as permissões de travessia dos diretórios superiores.

```bash
mkdir -p data imports
sudo chown mensageria:mensageria data imports
sudo chmod 700 data imports
```

### 3.2. Configuração da Meta

São necessários aplicativo, portfólio empresarial, WABA, número de telefone registrado, usuário de sistema, token e permissões compatíveis com as operações utilizadas. A integração utiliza `whatsapp_business_management` e `whatsapp_business_messaging`.

Configure o webhook HTTPS para `/webhook/whatsapp`, o token de verificação e a inscrição nos eventos de mensagens da WABA. A verificação GET e a assinatura das notificações POST são validadas pelo sistema. O endereço de health check não substitui um teste real da integração.

Não fixe IDs reais ou credenciais nesta documentação. Verifique a versão suportada da Graph API e as permissões do aplicativo na configuração da Meta antes de atualizar uma instalação.

### 3.3. Variáveis de ambiente

Utilize o modelo `deploy/.env.example` (ou o modelo equivalente no checkout) para criar `.env` **somente se ainda não existir**. Os serviços devem utilizar o mesmo arquivo e escopo.

| Variável | Finalidade |
|---|---|
| `META_API_VERSION` | Versão configurada da Graph API (padrão do código: v25.0) |
| `META_ACCESS_TOKEN` | Token de acesso |
| `META_PHONE_NUMBER_ID` | ID do número |
| `META_BUSINESS_ID` | ID do portfólio empresarial |
| `META_WABA_ID` | ID da WABA |
| `META_APP_ID` | ID do aplicativo |
| `META_APP_SECRET` | Segredo para validação da assinatura |
| `META_WEBHOOK_VERIFY_TOKEN` | Token de verificação do webhook |
| `MENSAGERIA_DB_PATH` | Caminho do SQLite; preferir caminho absoluto |
| `MENSAGERIA_WORKER_INTERVAL` | Intervalo do worker em segundos |
| `MENSAGERIA_WORKER_BATCH_SIZE` | Quantidade de eventos por lote |
| `MENSAGERIA_ADMIN_ENABLED` | Habilita a área administrativa |
| `MENSAGERIA_ADMIN_SECRET_KEY` | Chave de sessão, com pelo menos 64 caracteres |
| `MENSAGERIA_ADMIN_SESSION_MINUTES` | Duração da sessão, entre 5 e 480 minutos (padrão: 60) |
| `MENSAGERIA_DISPATCHER_ENABLED` | Habilita processamento automático de disparos |
| `MENSAGERIA_DISPATCHER_INTERVAL` | Intervalo de consulta em inatividade, entre 0,5 e 300 segundos |
| `MENSAGERIA_DISPATCHER_RATE` | Velocidade máxima configurada, maior que zero e até 1 mensagem/s |
| `MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT` | Parâmetro de recuperação de tentativas |
| `MENSAGERIA_LIMITS_MAX_AGE` | Idade máxima do último registro de limite, em segundos (padrão: 900) |
| `MENSAGERIA_LIMITS_SAFETY_MARGIN` | Margem operacional subtraída do limite nominal (padrão: 100) |
| `MENSAGERIA_INBOX_REPLY_ENABLED` | Habilita respostas pelo atendimento |
| `MENSAGERIA_INBOX_REPLY_STAFF_ENABLED` | Habilita a possibilidade de resposta por membros da equipe autorizados |
| `MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID` | Quando preenchida, restringe respostas a um contato de teste |

Exemplo inicial conservador (preencha credenciais e chave por canal seguro):

```ini
META_API_VERSION=v25.0
META_ACCESS_TOKEN=
META_PHONE_NUMBER_ID=
META_BUSINESS_ID=
META_WABA_ID=
META_APP_ID=
META_APP_SECRET=
META_WEBHOOK_VERIFY_TOKEN=

MENSAGERIA_DB_PATH=/opt/conasems.mensageria/data/mensageria.db
MENSAGERIA_WORKER_INTERVAL=2
MENSAGERIA_WORKER_BATCH_SIZE=100

MENSAGERIA_ADMIN_ENABLED=true
MENSAGERIA_ADMIN_SECRET_KEY=
MENSAGERIA_ADMIN_SESSION_MINUTES=60

MENSAGERIA_DISPATCHER_ENABLED=false
MENSAGERIA_DISPATCHER_INTERVAL=1
MENSAGERIA_DISPATCHER_RATE=1
MENSAGERIA_LIMITS_MAX_AGE=900
MENSAGERIA_LIMITS_SAFETY_MARGIN=100

MENSAGERIA_INBOX_REPLY_ENABLED=false
MENSAGERIA_INBOX_REPLY_STAFF_ENABLED=false
MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID=
```

Gere uma chave de sessão aleatória, por exemplo com `venv/bin/python -c 'import secrets; print(secrets.token_hex(48))'`. Não publique o resultado. Proteja o `.env` com permissões restritas (por exemplo, proprietário autorizado e grupo do serviço, modo 640; se o serviço for o proprietário, 600).

### 3.4. Inicialização

Os comandos a seguir são **somente para uma base nova e vazia**. A sequência não substitui migrações históricas de uma instalação existente.

```bash
cd /opt/conasems.mensageria
sudo -u mensageria venv/bin/python -c 'from conasems.mensageria.storage import init_db; init_db()'
sudo -u mensageria venv/bin/python scripts/init_db.py
sudo -u mensageria venv/bin/python scripts/migrar_limites.py
sudo -u mensageria venv/bin/python scripts/capacidade.py migrar
sudo -u mensageria venv/bin/python scripts/migrar_equipe.py
sudo -u mensageria venv/bin/python scripts/migrar_controle_consolidado.py --confirmar
sudo -u mensageria venv/bin/python scripts/migrar_conciliacao_mensal.py --confirmar
sudo -u mensageria venv/bin/python scripts/migrar_correcoes_contatos.py
sudo -u mensageria venv/bin/python scripts/migrar_ocorrencias.py --confirmar
sudo -u mensageria venv/bin/python scripts/migrar_reprocessamento.py
```

Crie o primeiro administrador. A senha é solicitada interativamente:

```bash
sudo -u mensageria venv/bin/python scripts/usuarios.py criar admin \
  --nome "Administrador" --perfil admin --operador instalacao
```

Execute os testes e confira o esquema. Antes de habilitar o dispatcher, sincronize templates e limites e inicialize a capacidade local. O bootstrap importa histórico e **só pode ser realizado uma vez por escopo**; escolha a reserva histórica de acordo com os dados disponíveis, sem pressupor capacidade não consumida.

```bash
sudo -u mensageria venv/bin/python scripts/sincronizar_templates.py
sudo -u mensageria venv/bin/python scripts/sincronizar_limites.py
sudo -u mensageria venv/bin/python scripts/capacidade.py importar-historico --reserva-historica 100
```

O último comando é uma simulação. Revise o resultado e adicione `--confirmar` apenas quando a reserva estiver adequada. Não repita o bootstrap em produção já inicializada.

**Observação:** a sequência de instalação nova foi documentada a partir do código e das migrações existentes; deve ser validada em uma instalação de teste antes de provisionar um novo ambiente.

## 4. Implantação e serviços

Ambiente de referência: `/opt/conasems.mensageria`, usuário `mensageria`, Gunicorn em loopback (`127.0.0.1:8091`) e Nginx na frente do serviço HTTP. Confirme a porta nas unidades do checkout.

| Unidade systemd | Finalidade |
|---|---|
| `conasems-mensageria.service` | HTTP, administração e webhooks |
| `conasems-mensageria-worker.service` | Processamento assíncrono de eventos |
| `conasems-mensageria-dispatcher.service` | Envio contínuo das campanhas |
| `conasems-mensageria-templates.timer` e serviço correspondente | Sincronização periódica dos templates |
| `conasems-mensageria-limits.timer` e serviço correspondente | Atualização de limite e qualidade Meta |
| `conasems-mensageria-analytics.timer` e serviço correspondente | Atualização das métricas de templates |

Na configuração observada em produção, templates e limites são sincronizados a cada cinco minutos, e analytics a cada 30 minutos. Consulte as unidades efetivas para confirmar a frequência.

Revise os modelos em `deploy/systemd/` antes de instalá-los. Em uma implantação inicial:

```bash
sudo install -m 644 deploy/systemd/*.service /etc/systemd/system/
sudo install -m 644 deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload

sudo systemctl enable --now conasems-mensageria.service
sudo systemctl enable --now conasems-mensageria-worker.service
sudo systemctl enable --now conasems-mensageria-templates.timer
sudo systemctl enable --now conasems-mensageria-limits.timer
sudo systemctl enable --now conasems-mensageria-analytics.timer
```

Configure o Nginx a partir de `deploy/nginx/conasems-mensageria.conf`, ajuste domínio e certificados, mantenha o Gunicorn fora da internet e valide com `sudo nginx -t` antes de recarregar o proxy.

### Proteções HTTP (versão 1.1 — etapa inicial)

- Webhook e demais requisições: limite de 2 MiB; login: 16 KiB.
- Importação de campanha e correção em lote de contatos: até 55 MiB no transporte. A aplicação permite esse limite maior somente para usuários autenticados com a permissão correspondente; os limites de arquivo continuam definidos nos serviços.
- Nginx: limitação das requisições POST de login por endereço IP (6/minuto, burst 5) e global (60/minuto, burst 20). O excesso retorna HTTP 429. Webhooks e páginas normais não compartilham essa cota.
- O arquivo de Nginx contém declarações no contexto `http` e deve ser incluído uma única vez. Valide a configuração efetiva e preserve ajustes locais e certificados antes da troca. Não confie em valores X-Forwarded-For enviados pelo cliente.
- Necessário Flask 3.1 ou superior (linha 3.x) para os limites por requisição. Execute `venv/bin/python scripts/testar_tudo.py --suite seguranca_http` antes de reiniciar o serviço.


O dispatcher deve ser habilitado deliberadamente após a conferência de configurações, fila, limites, tarifas e orçamentos. Ao habilitá-lo, campanhas elegíveis já agendadas podem começar a ser enviadas.

```bash
sudo systemctl start conasems-mensageria-dispatcher.service
```

Para uma parada controlada, use `sudo systemctl stop conasems-mensageria-dispatcher.service` e aguarde a conclusão do processo. Não force a interrupção de uma chamada de envio em andamento. Não execute um segundo dispatcher ou disparos manuais em paralelo.

## 5. Campanhas e disparos

### 5.1. Conceitos

Uma **campanha** representa uma ação de comunicação e possui um único template e idioma. Pode conter diversos **conjuntos de envios**, cada um com destinatários, orçamento, agendamento e histórico próprios. O consolidado agrega os resultados desses conjuntos.

Internamente, o modelo original `campaigns` contém os conjuntos; `campaign_collections` identifica as campanhas consolidadas. Por compatibilidade, vários comandos legados utilizam `campaign_id` para identificar **o conjunto**, não a campanha consolidada. Confira os IDs antes de agir.

### 5.2. Fluxo recomendado pela interface

1. Crie uma campanha e selecione o template.
2. Crie um conjunto de envios.
3. Importe o CSV, mapeie telefone, nome e variáveis do template, revise a prévia e confirme.
4. Revise destinatários inválidos, duplicados, bloqueados, sem consentimento ou em conflito.
5. Valide a campanha e os destinatários.
6. Autorize os orçamentos mensal, global da campanha e do conjunto.
7. Aprove e agende conforme o fluxo apresentado pela interface.
8. Acompanhe a fila, previsão de conclusão, status, falhas e valores.
9. Após a conclusão, consulte Analytics e gere os relatórios.

O sistema registra horário de início e término dos conjuntos. O término do processamento não significa que todos os destinatários receberam ou leram a mensagem.

Contatos já presentes nos outros conjuntos da mesma campanha são protegidos contra duplicação na importação normal. Reprocessamento é uma ação específica, que exige nova conferência e não equivale à importação comum.

O administrador pode excluir campanhas ou conjuntos nunca executados, desde que a verificação de segurança permita. Havendo tentativas, mensagens ou outros vínculos protegidos, a exclusão é bloqueada; use encerramento ou cancelamento quando apropriado.

### 5.3. Status dos destinatários

| Status interno | Significado |
|---|---|
| `pending` | Aguardando preparação |
| `queued` | Na fila de disparos |
| `processing` | Tentativa em processamento |
| `accepted` | Solicitação aceita pela API, sem confirmação posterior de envio |
| `sent` | Envio reportado pela Meta, sem confirmação de entrega |
| `delivered` | Entrega confirmada, sem leitura registrada |
| `read` | Leitura confirmada |
| `failed` | Falha registrada |
| `skipped` / `cancelled` | Ignorado ou cancelado |
| `uncertain` | Resultado que exige verificação administrativa |

Os status atuais são mutuamente exclusivos. Para contabilizar **entregues incluindo lidas**, some `delivered + read`. A taxa de leitura deve explicitar esse denominador. Os números podem mudar após o encerramento porque os webhooks continuam chegando.

### 5.4. Limites e dispatcher

O sistema consulta limite e qualidade do telefone e da WABA, valida consistência e atualidade da consulta e contabiliza o consumo local em janela móvel de 24 horas. A capacidade é uma **estimativa conservadora**, não uma consulta ao consumo total de todos os aplicativos do portfólio.

O pressuposto operacional atual é que somente esta plataforma utiliza o portfólio para os disparos. Se houver outros emissores, reavalie a política de capacidade e a margem antes de enviar.

O dispatcher respeita o menor espaço disponível imposto por capacidade, elegibilidade e orçamento. A cadência de até uma mensagem por segundo considera o tempo do processamento; atrasos da API podem reduzir a velocidade efetiva.

Se a capacidade estiver esgotada, a fila aguarda a liberação pela janela móvel ou uma atualização válida do limite. Não faça novos disparos manuais para contornar o bloqueio. Falhas de configuração, qualidade, dados desatualizados e tentativas incertas também podem impedir o envio.

## 6. Contatos e entregabilidade

- Consentimento e histórico de opt-in/opt-out.
- Grupos de contatos e exportação de registros.
- Normalização de telefones nacionais com DDD, presumindo Brasil quando o DDI estiver ausente; números internacionais devem ser informados de modo inequívoco.
- Avaliação de números legados de oito dígitos e inclusão do nono dígito quando aplicável, sem confundir número principal e identificador recebido da Meta.
- Preservação de aliases e análise de conflitos de identidade.

### Status operacional

| Status | Tratamento |
|---|---|
| Ativo | Pode ser elegível a campanhas, conforme consentimento e demais regras |
| Opt-out | Não autoriza campanhas; respeitar cancelamento |
| Bloqueado por erro | Suspende campanhas até revisão e reativação |
| Bloqueado manualmente | Suspende campanhas por decisão administrativa, inclusive número de outra pessoa |

A apuração de entregabilidade contabiliza entregas, leituras e falhas. O bloqueio automático ocorre após três falhas consecutivas de entrega classificadas pelo sistema (código 131026). Uma entrega confirmada interrompe a sequência antes do bloqueio. Depois de bloqueado, o contato exige revisão administrativa.

A correção do número é auditada; a normalização não comprova titularidade, consentimento ou existência de WhatsApp. Não altere números históricos de mensagens enviadas para simular uma entrega diferente.

A área de qualidade e os relatórios CSV permitem encaminhar problemas ao call center para saneamento controlado da base. A equipe deve confirmar a identidade e o número correto antes de reativar um contato.

## 7. Atendimento

A Caixa de entrada apresenta conversas e mensagens recebidas, incluindo reações quando identificadas. O atendimento é organizado em **aberto** ou **resolvido**, com responsável quando atribuído. Os registros internos de leitura são preservados, mas não substituem o fluxo de resolução.

Atendentes podem assumir conversas abertas sem responsável, responder quando autorizados e resolver seus atendimentos. Gestores e administradores possuem controles adicionais conforme a política de acesso. Uma nova mensagem pode reabrir o atendimento, de acordo com o estado registrado.

Respostas rápidas facilitam a operação. A resposta em texto requer habilitação do recurso, permissão do usuário, identificação confirmada, atendimento elegível e mensagem recebida dentro da janela de 24 horas. Usuários não administradores precisam de autorização individual e assumir o atendimento antes de responder. Restrições de consentimento e identidade continuam sendo avaliadas. Bloqueio por falhas de campanha não equivale, por si só, a proibição de atendimento.

Não tente reenviar resposta incerta sem revisar o resultado anterior. Não confunda a resolução interna do atendimento com confirmação de leitura pelo destinatário.

## 8. Financeiro

### 8.1. Orçamentos e tarifas

O financeiro usa números inteiros em milionésimos de real e cálculos monetários precisos. A interface formata valores em reais no padrão brasileiro, mantendo a precisão unitária necessária.

- Tarifas por categoria e data de vigência, com fonte e histórico.
- Orçamento mensal da plataforma.
- Orçamento global por campanha consolidada.
- Distribuição e limites por conjunto de envios.
- Reserva financeira antes de cada disparo.
- Bloqueio preventivo por tarifa ou orçamento insuficiente.

Alterações de fonte são auditadas sem reescrever a tarifa histórica. Alterações de valor devem respeitar vigência e regras financeiras. Não edite diretamente tabelas financeiras.

### 8.2. Apuração e conciliação

| Conceito | Significado |
|---|---|
| Autorizado | Limite aprovado |
| Comprometido | Valores reservados, estimados, incertos ou confirmados segundo as regras do ledger |
| Apurado | Estimativa calculada a partir dos eventos de tarifação e das tarifas cadastradas |
| Confirmado | Valor confirmado mediante procedimento de reconciliação |
| Disponível | Saldo de orçamento conforme compromissos registrados |

O ledger registra estados `reserved`, `estimated`, `uncertain`, `released` e `confirmed`. Eventos de pricing da Meta informam se a mensagem é tarifável, gratuita ou se há informação insuficiente/divergente. Os eventos de uma mesma mensagem não devem ser somados como cobranças diferentes.

A apuração distingue falhas de entrega e valores pendentes. A confirmação da fatura **não** se deduz apenas dos webhooks. A conciliação mensal permite registrar e revisar valores de cobrança, sem exigir confirmação manual de cada mensagem e sem alterar automaticamente o saldo do ledger. Divergências e resultados incertos devem ser acompanhados.

A análise operacional de falhas é agrupada por código de erro (ou motivo, quando não houver código), evitando revisar centenas de ocorrências individualmente.

A tarifa efetiva deve ser mantida conforme a categoria, vigência e contrato aplicáveis; valores de testes e estimativas históricas não são uma tabela de preços atual.

## 9. Analytics e relatórios

A página principal do Analytics apresenta os resultados consolidados de campanhas, com navegação para o detalhe. Cada campanha permite consultar seus conjuntos e resultados consolidados, como destinatários, entregues, lidas, falhas, participação e valores.

**Origem dos dados:**

- Entrega e leitura: eventos locais da Meta associados às mensagens e aos conjuntos.
- Respostas: mensagens recebidas após os envios, associadas segundo o critério de atribuição do sistema. Indicam associação temporal, não causalidade comprovada.
- Cliques: métricas agregadas pela Meta por template e dia UTC. Não existe atribuição individual confiável dos cliques a uma campanha ou conjunto apenas com esses dados.
- Cliques únicos diários somados não equivalem necessariamente ao número de pessoas únicas no período.
- Métricas ausentes não são zeros; os totais podem ser parciais.

O período da consulta à Meta deve abranger a data dos disparos e a evolução do engajamento. A virada do dia UTC ocorre antes da meia-noite em Brasília. Leituras, cliques e respostas podem chegar após o envio; reavalie os resultados após alguns dias.

### Exportações

A central de relatórios e o detalhe de campanha/conjunto oferecem exportações conforme permissões e escopo:

- Relatório executivo PDF de campanha encerrada.
- CSV de resultados por campanha ou conjunto.
- CSV de destinatários, com status de envio, entrega, leitura e falha.
- CSV de contatos, mensagens, qualidade cadastral e erros de entrega, conforme perfil.

Exportações com dados pessoais exigem autorização e tratamento restrito. IDs e telefones não devem ser formatados como números de quantidade. Quantidades usam ponto de milhar e valores exibidos em reais usam vírgula decimal.

## 10. Usuários e segurança

| Perfil | Escopo resumido |
|---|---|
| Administrador | Administração integral, permissões, auditoria, tarifas, exclusão elegível e análise de ocorrências |
| Gestor | Gestão operacional de campanhas, contatos, orçamento, conciliação, atendimento e relatórios conforme política |
| Atendente | Caixa de entrada, fluxo de atendimento e respostas condicionadas à autorização |
| Consulta | Visão geral, Analytics e relatórios consolidados sem exportação pessoal por padrão |

O perfil Atendente corresponde à chave legada `operator` no banco, e a CLI utiliza `attendant` para o cadastro. A autorização de respostas por equipe não é concedida automaticamente pelo perfil.

A política efetiva encontra-se em `access_policy.py` e nas validações dos serviços. Permissões desconhecidas são recusadas. A interface não é a única barreira de acesso.

Práticas operacionais:

- Restringir acesso ao `.env`, banco, backups e arquivos de importação/exportação.
- Não armazenar tokens, senhas ou dados pessoais no Git.
- Manter HTTPS, senhas individuais, sessões protegidas e contas sem compartilhamento.
- Registrar consentimento, respeitar opt-out e usar apenas públicos autorizados.
- Revisar usuários ativos, permissões e logs regularmente.
- Manter auditoria de operações sensíveis. Justificativas são exigidas nas ações que efetivamente requerem motivação; os fluxos rotineiros não devem impor texto redundante.
- Aplicar política institucional de acesso, retenção, descarte e tratamento de dados pessoais.

### 10.1. Proteção de autenticação (v1.1)

Além dos limites de requisições POST de login no Nginx, cada conta ativa é bloqueada por 15 minutos após cinco falhas de senha nos últimos 15 minutos (janela móvel). Tentativas durante o bloqueio não prorrogam o prazo. Um login válido limpa a contagem; alteração de senha também limpa o bloqueio. O controle persiste no SQLite e não cria contadores para usuários desconhecidos. A migração preserva bloqueios existentes; para falhas anteriores, somente o início da janela antiga está disponível.

A auditoria registra falhas, bloqueios e desbloqueios, sem armazenar senhas. Para login e logout, o IP do cliente é obtido do cabeçalho sobrescrito pelo Nginx somente quando a conexão vem do proxy de loopback. O Gunicorn deve continuar restrito ao loopback. A verificação scrypt ocorre fora da transação de escrita, com revalidação da conta e do bloqueio antes de aceitar a autenticação.

Na implantação, antes de reiniciar o serviço web:

```bash
mpy scripts/migrar_protecao_login.py
mpy scripts/migrar_protecao_login.py --confirmar
```

Recuperação administrativa pelo terminal, caso a conta esteja bloqueada:

```bash
mpy scripts/usuarios.py bloqueios
mpy scripts/usuarios.py desbloquear NOME_DE_USUARIO --operador RESPONSAVEL --confirmar
```

O desbloqueio limpa apenas a contagem e o bloqueio; não altera senha, perfil, sessões nem ativa contas desativadas. Acesso SSH e permissões sobre o banco devem ser restritos. O bloqueio pode ser provocado novamente por terceiros que conheçam o nome de usuário; não substitui autenticação multifator. Nenhuma aprovação por um segundo administrador é necessária.

## 11. Operação e diagnóstico

Execute a partir da raiz do projeto. Nos exemplos, `mpy` é o atalho de operação utilizado no servidor. Em ambientes sem o atalho, utilize `sudo -u mensageria /opt/conasems.mensageria/venv/bin/python` no lugar de `mpy`. Para testes, o comando pode ser executado diretamente pelo Python do ambiente virtual, sem acessar as credenciais reais.

### 11.1. Consultas e sincronizações

```bash
cd /opt/conasems.mensageria

curl -fsS https://conasemsmensageria.lflr.com.br/health
mpy scripts/status.py
mpy scripts/status_dispatcher.py
mpy scripts/fila.py estatisticas
mpy scripts/campanhas.py listar
mpy scripts/limites.py status
mpy scripts/capacidade.py status
mpy scripts/financeiro.py orcamentos
mpy scripts/apurar_financeiro.py --mes AAAA-MM
mpy scripts/reconciliar_financeiro.py relatorio --mes AAAA-MM
mpy scripts/respostas.py pendencias
```

Substitua `AAAA-MM` pelo mês desejado. A consulta financeira não confirma cobrança nem altera orçamento.

Sincronizações (fazem consultas externas e/ou atualizam a base):

```bash
mpy scripts/sincronizar_templates.py
mpy scripts/sincronizar_limites.py
mpy scripts/analytics.py sincronizar --inicio AAAA-MM-DD --fim AAAA-MM-DD
```

Para consultar a base local de Analytics sem sincronizar, use `scripts/analytics.py relatorio` com as mesmas datas.

Comandos adicionais: `listar_contatos.py`, `listar_mensagens.py`, `listar_eventos.py`, `listar_templates_local.py`, `listar_conflitos.py`, `validar_campanha.py`, `controlar_campanha.py`, `registros_financeiros.py`, `financeiro.py`, `recuperar_disparos.py`, `corrigir_telefones_legados.py` e `usuarios.py`. Consulte `--help` dos que utilizam argumentos. Prefira a interface administrativa para operações de negócio; scripts antigos podem utilizar IDs de conjuntos e ter controles de confirmação próprios.

### 11.2. Serviços e logs

```bash
systemctl status conasems-mensageria.service --no-pager
systemctl status conasems-mensageria-worker.service --no-pager
systemctl status conasems-mensageria-dispatcher.service --no-pager
systemctl list-timers --all | grep mensageria

sudo journalctl -u conasems-mensageria.service -n 50 --no-pager
sudo journalctl -u conasems-mensageria-worker.service -n 50 --no-pager
sudo journalctl -u conasems-mensageria-dispatcher.service -f
sudo journalctl -u conasems-mensageria-limits.service -n 30 --no-pager
sudo journalctl -u conasems-mensageria-analytics.service -n 30 --no-pager
```

O monitor do dispatcher diferencia configuração habilitada, estado systemd, sinal recente e situação de processamento. A aplicação pode estar saudável enquanto o dispatcher estiver parado ou bloqueado.

### 11.3. Diagnóstico rápido

| Sintoma | Conferência |
|---|---|
| Health indisponível | Nginx, Gunicorn, serviço HTTP, porta, permissões e logs |
| Eventos não chegam | HTTPS, inscrição da WABA, configuração/assinatura do webhook |
| Eventos pendentes | Serviço worker e erros de processamento |
| Campanha não começa | Status, agendamento, validação, elegibilidade, orçamento, disponibilidade do dispatcher |
| Fila aguardando capacidade | Limite e qualidade, atualidade do snapshot e unidades em janela móvel |
| Financeiro pendente | Eventos de pricing, tarifas vigentes e conciliação mensal |
| Cliques ausentes | Período UTC, última sincronização, template e dados disponibilizados pela Meta |
| Resposta indisponível | Habilitação, contato de teste, prazo, consentimento, identidade, perfil, autorização e atribuição |
| Erro 131026 | Ocorrências agrupadas, histórico de entregas e qualidade cadastral; não presumir automaticamente a causa individual |
| Erro 131047 | Verificar a janela de atendimento e se o uso de template é necessário |
| Estado incerto | Interromper novas tentativas relacionadas, verificar eventos e usar recuperação administrativa |

Os comandos `scripts/recuperar_disparos.py listar` e `scripts/respostas.py pendencias` ajudam na verificação de tentativas. Não repita chamadas com resultado desconhecido. Reprocessamento de falhas exige elegibilidade, revisão e autorização; não há reenvio automático indiscriminado.

## 12. Banco de dados, backup e migrações

Principais domínios de persistência:

| Domínio | Tabelas de referência |
|---|---|
| Eventos | `webhook_events`, `message_status`, `message_pricing` |
| Identidade | `contacts`, `contact_consents`, `contact_aliases`, `contact_conflicts` |
| Grupos e qualidade | `contact_groups`, `contact_group_members`, `contact_delivery_health`, `contact_delivery_actions` |
| Mensagens e atendimento | `messages`, `inbox_conversation_state`, `inbox_message_reads`, `inbox_quick_replies` |
| Campanhas | `campaign_collections`, `campaign_collection_sets`, `campaigns`, `campaign_recipients`, tabelas de auditoria |
| Financeiro | `financial_rates`, `financial_monthly_budgets`, `financial_collection_budgets`, `financial_campaign_budgets`, `financial_ledger`, `financial_monthly_reconciliations` |
| Capacidade | `messaging_limit_snapshots`, `messaging_quota_events`, `messaging_quota_bootstrap` |
| Analytics | `template_analytics_daily`, `template_analytics_sync` |
| Administração | `admin_users`, `admin_audit`, `admin_reply_permissions` |

### Backup consistente

O SQLite utiliza WAL. Não copie apenas o arquivo principal enquanto houver escrita. Utilize a API de backup SQLite:

```bash
cd /opt/conasems.mensageria
sudo -u mensageria venv/bin/python - <<'PY'
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from conasems.mensageria.storage import get_connection, get_db_path

os.umask(0o077)
path = get_db_path().parent / ("backup_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".db")
source = get_connection()
try:
    backup = sqlite3.connect(str(path))
    try:
        source.backup(backup)
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        print("Backup validado:", path)
    finally:
        backup.close()
finally:
    source.close()
PY
```

Mantenha uma cópia protegida fora do servidor, com retenção e teste de restauração. Faça backup antes de migrações, intervenções administrativas em massa ou atualização relevante.

Para restauração, interrompa os serviços que escrevem no banco e os timers pertinentes, preserve uma cópia do conjunto de arquivos anterior (incluindo WAL/SHM se existirem), valide a cópia a restaurar e restaure com proprietário e permissões adequados. Não misture um WAL antigo com uma base restaurada. Confirme a integridade e o estado da fila antes de reabilitar o dispatcher.

### Migrações

`scripts/migrar_*.py` e os módulos de esquema documentam as evoluções do banco. Parte dos comandos exige `--confirmar`; outros escrevem imediatamente. Não há pressuposto de que todos tenham o mesmo modo de simulação ou possam ser executados indiscriminadamente em ordem alfabética.

Para atualizar uma instalação existente:

1. Verifique versão do código, configuração e esquema atual.
2. Faça backup e valide em uma cópia isolada.
3. Pare de forma controlada os processos que possam interferir na migração.
4. Aplique apenas as migrações exigidas pela versão, conforme instrução de manutenção.
5. Valide integridade, vínculos, fila, configuração, sincronizações e saúde.
6. Reative os serviços apropriados.

## 13. Testes automatizados

As suítes `scripts/testar_*.py` utilizam saída padronizada de `unittest`. O executador central é `scripts/testar_tudo.py`. Cada suíte roda em um processo separado, com ambiente sanitizado e banco temporário ou em memória.

```bash
# Executar toda a suíte
venv/bin/python scripts/testar_tudo.py

# Listar as suítes
venv/bin/python scripts/testar_tudo.py --listar

# Executar suítes selecionadas por trecho do nome
venv/bin/python scripts/testar_tudo.py --suite financeiro
venv/bin/python scripts/testar_tudo.py --suite atendimento --suite respostas

# Executar uma suíte diretamente
venv/bin/python scripts/testar_dispatcher.py
```

A opção `--timeout` define o tempo máximo por suíte (padrão: 180 segundos). Não execute com a opção `-O` do Python, pois testes legados utilizam `assert`.

### Cobertura funcional

- Administração, autenticação, equipe, permissões, auditoria, visões gerais e layout.
- Campanhas, conjuntos, importação, destinatários, exclusão, controle operacional e recuperação.
- Contatos, consentimentos, grupos, qualidade, correções e normalização.
- Dispatcher, velocidade, capacidade, limites, bloqueios e reserva financeira.
- Financeiro, tarifas, estimativas, orçamento global, apuração e conciliação.
- Atendimento, respostas, recursos da caixa de entrada e fluxo de resolução.
- Analytics, relatórios PDF e exportações.

### Isolamento e padrão

`suporte_testes.py` prepara um ambiente independente antes da importação do código em cada execução. Protege contra conexões SQLite fora do diretório temporário, chamadas acidentais de rede e execução de subprocessos externos. `fixture_testes.py` e `fixture_financeiro.py` fornecem dados sintéticos; não é necessário copiar a base real. Isso protege contra acessos acidentais, não constitui sandbox para código hostil.

Os 19 scripts legados sequenciais foram preservados como fluxos integrados, enquanto as demais suítes utilizam casos de teste individuais. Em novos testes, prefira métodos independentes, dados fictícios, asserções claras e nomes descritivos. Utilize o mesmo executador e não inclua tokens reais, números de terceiros ou envios reais.

Resultado consolidado da homologação de 23/12/2026:

```text
Suítes: 55 | Aprovadas: 55 | Não aprovadas: 0
Testes: 213 | Aprovados: 213 | Falhas registradas: 0
Erros registrados: 0 | Ignorados: 0
Falhas esperadas: 0 | Sucessos inesperados: 0
Erros de infraestrutura: 0
Tempo total: 25.529s
```

O tempo varia conforme o ambiente. A execução retorna código diferente de zero em caso de falha. Falhas e erros registrados podem incluir subtestes e erros de inicialização; portanto nem sempre representam casos distintos. A aprovação dos testes não elimina a necessidade de homologação funcional com público de teste autorizado e monitoramento de produção.

## 14. Manutenção e evolução

### Fechamento da versão 1.0

- [x] Infraestrutura, integração Meta e processamento de eventos.
- [x] Administração, campanhas consolidadas, fila, capacidade e controles de envio.
- [x] Contatos, entregabilidade, ocorrências, saneamento e reprocessamento.
- [x] Atendimento e permissões de resposta.
- [x] Financeiro, Analytics e relatórios.
- [x] Homologação funcional e simplificação dos fluxos.
- [x] Padronização e execução bem-sucedida das 55 suítes de testes.
- [ ] Revisão e aprovação final do README no repositório.
- [ ] Commit das alterações finais e criação/publicação da tag v1.0.0.

### Evolução após a versão 1.0

Acompanhar entregabilidade e qualidade, observar consumo/limites e tarifação, revisar permissões, manter backups testados, avaliar novas demandas da equipe e atualizar os testes e a documentação em cada entrega. Melhorias futuras devem ser planejadas separadamente, sem tratar recursos implementados nesta versão como pendências.

### Referências técnicas

- Meta for Developers — WhatsApp Business Platform: <https://developers.facebook.com/docs/whatsapp/>
- Flask: <https://flask.palletsprojects.com/>
- SQLite: <https://www.sqlite.org/docs.html>
- Python unittest: <https://docs.python.org/3/library/unittest.html>

Projeto de uso institucional do Conasems. Controle de acesso ao repositório, à conta Meta e à infraestrutura conforme as políticas da organização.
