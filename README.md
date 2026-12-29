# Conasems Mensageria

Plataforma institucional de comunicação do Conselho Nacional de Secretarias Municipais de Saúde (Conasems), integrada à WhatsApp Business Cloud API da Meta.

O sistema centraliza campanhas de comunicação, contatos e consentimentos, atendimento, acompanhamento de entregas, indicadores, gestão financeira e relatórios. A interface administrativa é uma aplicação web própria, sem dependência do Plone.

**Versão 1.2.2 — automação de manutenção.** Validação funcional concluída em 29/12/2026, com 84 suítes e 465 testes automatizados aprovados, sem falhas, erros ou testes ignorados. A homologação integral em servidor independente permanece planejada.

- Administração: <https://mensageria.beat-ti.com.br/admin/>
- Saúde da aplicação: <https://mensageria.beat-ti.com.br/health>
- Webhook: `https://mensageria.beat-ti.com.br/webhook/whatsapp`
- Domínio anterior: `conasemsmensageria.lflr.com.br` (redirecionamento temporário; webhook legado preservado durante a transição).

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
15. [Backup criptografado e recuperação](#15-backup-criptografado-e-recuperação-v11)
16. [Serviço SMTP administrativo](#serviço-smtp-administrativo-v11)
17. [Monitoramento operacional e alertas](#monitoramento-operacional-e-alertas-v11)
18. [Consulta administrativa de alertas](#consulta-administrativa-de-alertas-operacionais)
19. [Restauração supervisionada](#restauração-supervisionada-de-backup-v11)
20. [Provisionamento de servidor novo](#provisionamento-de-servidor-novo-v11)
21. [Recuperação de senha por e-mail](#recuperação-de-senha-por-e-mail-v11)
22. [Indexação e rastreamento](#indexação-e-rastreamento-v11)
23. [Monitoramento de atualizações](#monitoramento-de-atualizações-de-pacotes-v11)
24. [Interface e usabilidade](#24-interface-e-usabilidade-v12)
25. [Redefinição administrativa do MFA](#25-redefinição-administrativa-do-mfa-v121)
26. [Automação das consultas de pacotes](#26-automação-das-consultas-de-pacotes-v122)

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
| Administração | Usuários, perfis, autorização individual de respostas, auditoria, controle de exportações, alertas e atualização de pacotes |
| Minha segurança | Alteração de senha, MFA e gestão das próprias sessões |
| Infraestrutura | Backups age locais e no Google Cloud, SMTP, monitoramento e procedimentos assistidos de instalação/restauração |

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

Ambiente de referência: Debian GNU/Linux 13 (trixie), Python 3.13, Git, Nginx, SQLite, systemd, domínio HTTPS e conta empresarial do WhatsApp com aplicativo e número registrados na Meta. Para instalação nova, consulte [Provisionamento de servidor novo](#provisionamento-de-servidor-novo-v11). Os comandos manuais abaixo são referências parciais de configuração, não um instalador completo. Não os reaplique sobre produção.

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
venv/bin/python -m pip install -e . -r deploy/requirements-relatorios.txt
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
| `MENSAGERIA_ADMIN_SESSION_MINUTES` | Inatividade da sessão, de 5 a 60 minutos (padrão: 60; valores legados maiores limitados a 60) |
| `MENSAGERIA_ADMIN_ABSOLUTE_SESSION_MINUTES` | Duração máxima da sessão, entre o limite de inatividade e 480 minutos (padrão: 480) |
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
MENSAGERIA_ADMIN_ABSOLUTE_SESSION_MINUTES=480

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
| `conasems-mensageria-backup.timer` | Backup criptografado local a cada 6h |
| `conasems-mensageria-backup-upload.timer` | Cópia externa a cada 15 min |
| `conasems-mensageria-monitor.timer` | Monitoramento e alertas a cada 5 min |
| `conasems-mensageria-password-reset.timer` | Fila de recuperação de senha a cada minuto |
| `conasems-mensageria-updates.timer` | Consulta de atualizações diariamente às 07h |

Templates e limites são sincronizados a cada cinco minutos, e analytics a cada 30 minutos. As frequências são as da configuração de referência; confirme os timers efetivos e o fuso do servidor.

Em instalação nova, prefira o provisionador. Em produção existente, instale apenas as unidades revisadas e necessárias, preservando as configurações locais e os outros sites. Antes de habilitar serviços que enviam mensagens ou e-mails, confirme credenciais, filas, bloqueios e configuração. Consulte:

```bash
systemctl list-unit-files 'conasems-mensageria*'
systemctl list-timers --all | grep mensageria
sudo systemctl --failed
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
sudo systemctl enable --now conasems-mensageria-dispatcher.service
```

O comando acima também habilita a inicialização após reboot. A unidade usa `Restart=no`: não reinicia automaticamente após uma falha do processo, evitando retomar tentativas sem avaliação. Em produção, mantenha web e worker habilitados no boot. Para impedir deliberadamente o início do dispatcher no próximo reboot, use `sudo systemctl disable --now conasems-mensageria-dispatcher.service`, após conferir a fila.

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

Exportações com dados pessoais exigem autorização e tratamento restrito. Administrador e Gestor mantêm acesso aos CSVs pessoais; Consulta permanece restrito aos consolidados e Atendente não exporta dados pessoais. Antes de entregar cada CSV pessoal, o servidor reconfere a sessão persistida (inclusive MFA, expiração e revogação), o perfil atual e registra a operação administrativa com filtros, contagem e IP obtido do proxy confiável. A falha na auditoria impede a entrega. A exportação de mensagens não inclui o texto por padrão; para incluí-lo, selecione a opção e informe uma campanha ou um período completo. O relatório de destinatários e os lotes de qualidade para o call center mantêm suas colunas e seu fluxo.

Todos os CSVs passam por proteção comum contra interpretação de fórmulas em campos de texto, incluindo prefixos Unicode equivalentes e espaços/controles iniciais, e limites de registros e tamanho (100.000/32 MB em relatórios, 10.000/8 MB em qualidade). A proteção reduz o risco, mas não torna planilhas universalmente seguras: ao importar, use colunas de texto para os campos livres e telefones; evite reabrir CSVs regravados sem verificar os campos. CSVs já baixados não podem ser revogados pelo sistema. Restrinja seu armazenamento e compartilhamento às equipes autorizadas, e descarte as cópias quando deixarem de ser necessárias.

IDs e telefones não devem ser formatados como números de quantidade. Quantidades usam ponto de milhar e valores exibidos em reais usam vírgula decimal.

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

### 10.2. Autenticação em dois fatores (MFA, v1.1)

A política é aplicada no carregamento da identidade administrativa e não somente na tela de login. Administrador, Gestor e Atendente precisam cadastrar um autenticador TOTP e informar o segundo fator. Consulta é isento por padrão, mas pode ativar voluntariamente em **Minha segurança**, após confirmar a senha atual; se ativar, também passará a exigir o segundo fator. A mudança de perfil que torna o MFA obrigatório invalida a sessão anterior pela revisão de sessão já existente. Sessões antigas de perfis obrigatórios sem MFA serão recusadas no primeiro acesso após a implantação.

O fluxo tem um desafio persistente de cinco minutos, precedido por validação de senha. Até sua conclusão não há uma identidade administrativa autenticada. Apenas o desafio aleatório está no cookie assinado; o segredo do autenticador nunca é gravado no cookie. O QR é gerado localmente (SVG, sem serviços externos, sem depender de Pillow). O primeiro cadastro, para contas ainda não configuradas, é permitido após confirmação da senha: faça-o logo após a implantação, usando senhas confiáveis. TOTP usa seis dígitos e blocos de 30 segundos com tolerância de um bloco adjacente; contadores já aceitos não são reutilizáveis. Cinco falhas em 15 minutos bloqueiam a segunda etapa por 15 minutos; um novo desafio não limpa as falhas. Os dois passos de login usam a mesma rota POST protegida pelo Nginx.

O segredo é cifrado com AES-256-GCM, nonce aleatório e contexto associado à conta. A chave binária de 32 bytes é independente da chave de sessão e do SQLite. Dez códigos de recuperação aleatórios de 128 bits são exibidos uma única vez no cadastro; são armazenados somente como HMACs com chave derivada, e consumidos atomicamente. Não copie códigos, QR ou chaves para chamados, logs ou conversas. TOTP não é resistente a phishing; continue utilizando HTTPS e senhas únicas.

Dependências adicionais: `cryptography>=44` e `qrcode>=8,<9`. Implantação após instalar dependências, rodar os testes isolados e fazer backup do SQLite:

```bash
mpy scripts/mfa.py migrar
mpy scripts/mfa.py migrar --confirmar
mpy scripts/mfa.py preparar-chave --confirmar
mpy scripts/mfa.py verificar-chave
mpy scripts/mfa.py status
```

A migração é aditiva. A chave é criada uma única vez, com modo 600 e acesso restrito ao usuário do serviço, no arquivo `.admin_mfa.key` ao lado do SQLite (ou no caminho absoluto definido em `MENSAGERIA_ADMIN_MFA_KEY_FILE`). Não commite nem imprima a chave; mantenha backup criptografado separado do banco e teste sua restauração. Se já existirem registros MFA, a ferramenta não gera uma chave substituta automaticamente. Em caso de perda, restaure a chave original; um arquivo aleatório novo não conseguirá decifrar os segredos. Verifique também a sincronização de horário do servidor. Após validação, reinicie somente o serviço web, confira o health check e faça o primeiro login de administrador.

Recuperação emergencial pelo terminal (após verificar a identidade do titular por canal seguro):

```bash
mpy scripts/mfa.py redefinir NOME_DE_USUARIO --operador RESPONSAVEL --confirmar
```

O comando invalida sessões, fator antigo, códigos de recuperação e desafios da conta; emite apenas uma autorização de recadastro válida por 15 minutos. Entregue o código ao titular por canal seguro, sem registrá-lo em chamados. No próximo login, serão exigidos a senha, o código de recadastro e um novo TOTP. Não há acesso sem MFA para perfis obrigatórios, mesmo se a autorização de recadastro expirar. Nesse caso, reemita pelo terminal. Se um usuário de Consulta quiser abandonar o MFA facultativo, após confirmar a identidade dele o administrador pode executar:

```bash
mpy scripts/mfa.py desativar-consulta NOME_DE_USUARIO --operador RESPONSAVEL --confirmar
```

Este último comando é recusado para perfis obrigatórios. Ativação, uso de recuperação, redefinição e bloqueios são auditados sem segredos. Alterar ou recuperar a senha não desabilita um MFA já cadastrado. Não reverta a aplicação para código anterior que não aplica MFA após o cadastramento de fatores; a revisão de sessões também deverá preservar esta política.

### 10.3. Sessões revogáveis (v1.1)

Cada acesso completo cria um token aleatório de 256 bits. O banco guarda somente seu hash SHA-256, revisão da conta, confirmação MFA, início, última atividade e IP inicial. O cookie administrativo continua assinado, seguro, HttpOnly e SameSite; sozinho, sem um registro válido no servidor, não autoriza acesso. A sessão exige perfil ativo, revisão corrente e política MFA consistente. Não há dependência ou serviço adicional.

O padrão é 60 minutos sem atividade e máximo absoluto de 8 horas, inclusive com atividade contínua. Aumentar limites de configuração não prolonga sessões já emitidas. A última atividade é registrada com granularidade de 30 segundos para reduzir escrita concorrente no SQLite. Requisições automáticas da caixa de entrada, do dashboard e dos monitores não renovam a sessão. A navegação e os formulários contam como atividade. Uma página sem solicitações pode permanecer visível localmente até a próxima interação; não há nova autorização após vencer o limite. Dados administrativos não são armazenados em cache HTTP. Encerrar uma sessão remove o registro no servidor; uma cópia do cookie anterior não é válida. A revogação age sobre novas requisições, não cancela operações que já começaram.

Em **Minha segurança**, qualquer usuário encontra, na mesma página, alteração da própria senha, configuração/status de MFA e a seção **Minhas sessões**, com consulta e encerramento dos acessos próprios ou das demais sessões. Os endereços antigos de senha e sessões redirecionam para as respectivas seções. Em **Administração → Usuários → Sessões**, o administrador pode encerrar todos os acessos de uma conta, invalidando também os desafios de login pendentes. Alterações de senha, de perfil, de atividade da conta ou de MFA continuam invalidando a revisão das sessões. Início, encerramento e revogações são auditados sem credenciais; auditoria não contém token nem hash. Registros expirados/inválidos são eliminados ao emitir novas sessões; também podem ser removidos explicitamente por manutenção:

```bash
mpy scripts/migrar_sessoes.py
mpy scripts/migrar_sessoes.py --confirmar
mpy scripts/sessoes.py limpar --confirmar
# Emergência: invalida todos os acessos e desafios de uma conta, sem alterar senha/MFA.
mpy scripts/sessoes.py revogar NOME_DE_USUARIO --operador RESPONSAVEL --confirmar
```

A migração aditiva deve preceder a reinicialização do serviço web, após backup SQLite e testes. Todos precisarão fazer novo login uma vez após a implantação; o MFA cadastrado e seus códigos permanecem intactos. Não volte a uma versão que não valide sessões no servidor. Na restauração de backup, invalide todas as credenciais de sessão e desafios antigos antes de expor o site, para não reativar acessos revogados posteriormente. A rotina supervisionada de restauração descrita neste documento aplica o bloqueio de recuperação e a invalidação dos acessos anteriores.

## 11. Operação e diagnóstico

Execute a partir da raiz do projeto. Nos exemplos, `mpy` é o atalho de operação utilizado no servidor. Em ambientes sem o atalho, utilize `sudo -u mensageria /opt/conasems.mensageria/venv/bin/python` no lugar de `mpy`. Para testes, o comando pode ser executado diretamente pelo Python do ambiente virtual, sem acessar as credenciais reais.

### 11.1. Consultas e sincronizações

```bash
cd /opt/conasems.mensageria

curl -fsS https://mensageria.beat-ti.com.br/health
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

### Proteção do banco e backup consistente

O SQLite utiliza WAL. Não copie apenas o arquivo principal enquanto houver escrita. Use a rotina oficial de [backup criptografado](#15-backup-criptografado-e-recuperação-v11), que cria uma cópia consistente pela API SQLite, valida a integridade e cifra os arquivos.

Na infraestrutura de produção, o painel Linode/Akamai indica armazenamento criptografado e a consulta no Linux mostra que o banco está no sistema de arquivos raiz ext4, em /dev/sdb. Isso indica proteção em repouso na camada do provedor, não criptografia individual do arquivo SQLite. O banco permanece legível pelo processo autorizado e por root; o acesso indevido ao servidor ou à aplicação continua sendo um risco. Não copie bancos em texto claro para outros dispositivos. A criptografia adicional do SQLite (por exemplo, SQLCipher) permanece como avaliação futura, considerando gerenciamento de chaves, compatibilidade, migração, backups e testes.

Faça backup antes de migrações e intervenções relevantes. Para gerar e verificar os comprovantes de um novo backup no servidor:

```bash
sudo systemctl start conasems-mensageria-backup.service
mpy scripts/backup_mensageria.py listar
sudo systemctl start conasems-mensageria-backup-upload.service
mpy scripts/backup_externo.py status
```

Para recuperação, siga o [procedimento supervisionado](#restauração-supervisionada-de-backup-v11), com ensaio isolado, bloqueio de envios e validação da cópia. Evite restauração artesanal em produção ou armazenamento permanente de cópias descriptografadas.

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
- Segurança HTTP, autenticação, MFA, sessões, recuperação por e-mail, privacidade, indexação, backups, restauração, alertas, provisionamento e atualização de pacotes.

### Isolamento e padrão

`suporte_testes.py` prepara um ambiente independente antes da importação do código em cada execução. Protege contra conexões SQLite fora do diretório temporário, chamadas acidentais de rede e execução de subprocessos externos. `fixture_testes.py` e `fixture_financeiro.py` fornecem dados sintéticos; não é necessário copiar a base real. Isso protege contra acessos acidentais, não constitui sandbox para código hostil.

Os 19 scripts legados sequenciais foram preservados como fluxos integrados, enquanto as demais suítes utilizam casos de teste individuais. Em novos testes, prefira métodos independentes, dados fictícios, asserções claras e nomes descritivos. Utilize o mesmo executador e não inclua tokens reais, números de terceiros ou envios reais.

Referência histórica da homologação da versão 1.0, em 23/12/2026 (não representa a suíte ampliada da versão 1.1):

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

### Histórico das versões

| Versão | Principais entregas |
|---|---|
| 1.0.0 | Plataforma inicial de mensageria, campanhas, atendimento, financeiro e relatórios. |
| 1.1.0 | Segurança, MFA, sessões, privacidade, backups, recuperação, alertas e infraestrutura. |
| 1.1.1 | Consulta de orçamento de campanhas encerradas. |
| 1.2.0 | Responsividade, menu mobile, organização de usuários, cache de recursos estáticos e manual integrado. |
| 1.2.1 | Redefinição administrativa segura do MFA. |
| 1.2.2 | Automação do APT e consultas administrativas de pacotes. |

### Validação da versão 1.2

- 80 suítes aprovadas.
- 447 testes aprovados.
- Nenhuma falha ou erro registrado.
- Nenhum teste ignorado.
- Tempo de execução registrado: 45,600 segundos.
- Validação funcional realizada no ambiente existente.

### Próximas etapas

- Homologação do instalador em servidor independente.
- Teste integral de restauração de backup criptografado.
- Validação dos serviços após reinicialização.
- Liberação supervisionada da operação no novo ambiente.
- Acompanhamento contínuo das dependências e riscos de segurança.

### Referências técnicas

- Meta for Developers — WhatsApp Business Platform: <https://developers.facebook.com/docs/whatsapp/>
- Flask: <https://flask.palletsprojects.com/>
- SQLite: <https://www.sqlite.org/docs.html>
- Python unittest: <https://docs.python.org/3/library/unittest.html>

Projeto de uso institucional do Conasems. Controle de acesso ao repositório, à conta Meta e à infraestrutura conforme as políticas da organização.

## 15. Backup criptografado e recuperação (v1.1)

A rotina `scripts/backup_mensageria.py` usa a API de backup online do SQLite, verifica integridade e chaves estrangeiras, protege o banco e os segredos de configuração/MFA com age e publica apenas conjuntos completos. A chave privada de recuperação **não deve estar no servidor**. O temporário em texto claro é privado e removido ao final; isso não substitui criptografia do disco ou controle de acesso ao host. O manifesto externo permite verificar hashes dos arquivos cifrados; a verificação com a chave privada também valida o vínculo interno entre banco, configuração e chave MFA. A criptografia de destinatário não comprova autoria do backup.

### Instalação e operação

1. Instale age no Mac (Homebrew) e no servidor (APT). Gere uma identidade X25519 convencional com `age-keygen -o identity.key` (em versões com opção PQ, use `-pq=false`); guarde a identidade em local privado, com uma segunda cópia independente, e use `age-keygen -y identity.key > recipient.txt` para extrair a chave pública. Não sobrescreva uma identidade existente.
2. Instale somente a chave pública no servidor em `/etc/conasems-mensageria/backup-recipients.txt`, propriedade root, modo 0644. Proteja a integridade desse arquivo e nunca envie a identidade privada por SCP.
3. Instale os arquivos `deploy/systemd/conasems-mensageria-backup.{service,timer}` em `/etc/systemd/system/`, execute `sudo systemctl daemon-reload` e inicie manualmente a unidade de serviço. Verifique seu resultado antes de ativar o timer.
4. Ative o timer com `sudo systemctl enable --now conasems-mensageria-backup.timer`. O agendamento é 00h, 06h, 12h e 18h no horário de Brasília. A retenção é de 14 dias, mantendo no mínimo os três conjuntos válidos mais recentes. Conjuntos não reconhecidos ou com hashes inválidos são preservados para análise. Não há expurgo após falha na criação.

O diretório `/var/lib/conasems-mensageria-backup` é privado, criado pelo systemd, e contém um subdiretório por backup. Consulte-o com `mpy scripts/backup_mensageria.py listar`. A opção `--ultimo` retorna o nome do conjunto válido mais recente. A listagem não utiliza a chave privada e não garante que os dados possam ser descriptografados. O serviço não reinicia a aplicação, não cancela envios e não cria um banco vazio.

### Verificação e ensaio de recuperação no Mac

Copie o conjunto cifrado e o script `backup_mensageria.py` para um diretório privado (0700) fora do repositório, preservando a estrutura dos três arquivos do conjunto. Use um Mac com FileVault ou volume cifrado, sem sincronização automática de dados. Com Python 3 e age instalados:

```bash
python3 backup_mensageria.py verificar NOME_DO_BACKUP --identidade /caminho/privado/identity.key
python3 backup_mensageria.py preparar NOME_DO_BACKUP --identidade /caminho/privado/identity.key --destino /caminho/privado/recuperacao-teste
```

O destino deve ser novo; o comando jamais substitui um banco existente. A verificação descriptografa apenas em diretório temporário privado. A preparação grava uma cópia em texto claro e invalida sessões, desafios, códigos de recuperação e pedidos de redefinição pendentes; preserva os fatores MFA e bloqueios existentes. Pausa conjuntos ativos/agendados e registra um bloqueio de recuperação que impede o envio por quota, dispatcher e atendimento. Remova a cópia de teste quando não for mais necessária, observando as regras institucionais de proteção e retenção.

### Recuperação de produção (procedimento excepcional)

Não há promoção automática. Antes de qualquer troca, identifique o ponto de recuperação e registre as perdas potenciais. Pare dispatcher, aplicação web, processamento de eventos, timers de sincronização e backup, serviços disparados por esses timers e toda execução manual que possa alterar a base. Preserve o banco atual e arquivos WAL/SHM de forma consistente, além da configuração; nunca misture arquivos auxiliares SQLite de bancos diferentes. Valide e prepare a cópia em ambiente isolado com a versão correspondente do código. Preserve a chave MFA correspondente ao banco; não substitua a configuração original sem revisar credenciais atuais, endereços, caminho do banco, segredo de sessão e permissões (usuário de serviço, arquivos de segredo modo 0600). Mantenha os envios de campanhas e respostas desabilitados na configuração, mesmo durante os testes. Revise também contas, permissões, opt-outs, auditoria, eventos de webhook, lançamentos financeiros e mensagens enviadas depois do ponto do backup: elas podem não existir na cópia recuperada. Sincronize os limites atuais e reconcilie o consumo da janela móvel; se não for possível conhecer o consumo recente, aguarde a expiração da janela antes de liberar novos disparos.

Depois da promoção supervisionada, confirme o bloqueio com `mpy scripts/recuperacao_backup.py status`. Não libere enquanto houver conjuntos ativos ou destinatários antigos enfileirados, em processamento ou incertos, ou respostas pendentes/incertas. A liberação requer revisão operacional, financeira e de segurança, configuração de envios desabilitada, lock de dispatcher e registro de justificativa:

```bash
mpy scripts/recuperacao_backup.py liberar --operador IDENTIFICADOR --motivo "JUSTIFICATIVA DA RECONCILIACAO" --confirmar-conciliacao
```

A liberação não inicia serviços nem retoma campanhas. Reative-os somente após validação explícita. Não use esse comando para contornar pendências. Em caso de dúvida, mantenha o bloqueio.

### Limitações e continuidade

- Backup local não protege contra perda do servidor, ransomware ou comprometimento de root. Mantenha cópias cifradas independentes, idealmente imutáveis, e ensaie recuperação periodicamente. A segunda cópia automatizada no Google Cloud Storage está descrita na seção 15.1.
- Guarde separadamente o código versionado, configurações de implantação, dependências, unidades systemd e infraestrutura; a rotina não é imagem completa do host.
- Registre datas e resultados das verificações, monitore falhas da unidade de backup e acompanhe espaço em disco. Perda da identidade privada inviabiliza a recuperação dos arquivos cifrados. Não versione dados, backups ou segredos.
- A política inicial de seis horas e 14 dias é operacional e deve ser revisada conforme objetivos de recuperação e retenção institucional.

### 15.1. Segunda cópia no Google Cloud Storage

Projeto `conasemsmensageria`, bucket privado `gs://conasemsmensageria-backups` (Standard, `southamerica-east1`), controle uniforme de acesso, prevenção de acesso público, retenção de 30 dias não bloqueada permanentemente, ciclo de vida Delete após 90 dias e soft delete de sete dias adicionais. A conta `mensageria-backup@conasemsmensageria.iam.gserviceaccount.com` recebe somente `roles/storage.objectCreator` no bucket. Não atribua papéis de leitura, administração ou edição do projeto a essa conta. Revise também os membros do projeto e demais contas administrativas; eles podem ter permissões herdadas. A chave age privada permanece fora do servidor e do Google.

O Google recomenda identidade federada para workloads externos quando disponível. Na ausência de provedor de identidade de workload configurado na Linode, esta integração suporta uma credencial de conta de serviço dedicada, limitada à criação de objetos. Trate-a como segredo, mantenha registro/rotação e revogue chaves substituídas ou comprometidas. Se a organização bloquear a criação de chaves, mantenha essa política e configure federação separadamente. Não coloque a credencial em Git, logs, e-mail, storage público ou no arquivo .env.

Instale as dependências em ambiente virtual exclusivo (não altera as dependências do serviço web):
```bash
sudo python3 -m venv /opt/conasems-backup-gcs-venv
sudo /opt/conasems-backup-gcs-venv/bin/python -m pip --require-virtualenv install -r deploy/requirements-backup-gcs.txt
sudo /opt/conasems-backup-gcs-venv/bin/python -m pip check
```

Após criar uma chave exclusiva dessa conta, instale o JSON de credenciais como `/etc/conasems-mensageria/backup-gcs.json`, proprietário root:root, modo 0600. O systemd entrega uma cópia privada e somente leitura ao serviço por `LoadCredential`. Não é necessário dar acesso ao arquivo original ao usuário mensageria. A credencial não é a identidade age e não permite descriptografar bancos. Remova as cópias transitórias após instalação e teste.

Instale `deploy/systemd/conasems-mensageria-backup-upload.{service,timer}`, execute `sudo systemctl daemon-reload` e `sudo systemctl start conasems-mensageria-backup-upload.service`. Consulte `sudo journalctl -u conasems-mensageria-backup-upload.service -n 40 --no-pager` e `mpy scripts/backup_externo.py status`. Ative o timer somente após validar o primeiro upload e baixar/testar um objeto no Mac com a conta administrativa: `sudo systemctl enable --now conasems-mensageria-backup-upload.timer`.

O timer verifica novos conjuntos completos a cada 15 minutos, independentemente do timer de backup local. Empacota somente os dois arquivos age e o manifesto, em TAR sem conteúdo descriptografado, valida novamente os hashes e envia para `backups/NOME_DO_BACKUP.tar` com precondição de criação exclusiva. Confere tamanho, CRC32C, metadado SHA-256 e geração retornados pelo Cloud Storage. Registra o recibo em `/var/lib/conasems-mensageria-backup-upload` (0700), sem credenciais. O recibo representa a confirmação recebida no envio e não uma consulta atual ao bucket; os objetos expiram conforme a política. O status mostra a confirmação mais recente, a idade da cópia e pendências; a indicação de alerta é local e deve ser monitorada. Sem recibo, tenta novamente; se já existir objeto com o mesmo nome, não o considera automaticamente íntegro e cria um objeto de reenvio com nome aleatório. Assim, uma falha de rede após o upload pode ocasionar uma cópia adicional (sem perda nem sobrescrita), expirada pelo ciclo de vida normal. O cliente pode tentar remover um upload corrompido durante o tratamento de erro, mas a permissão exclusiva de criação não autoriza deleção. Nenhuma falha do Google interrompe o backup local.

No Mac, com a conta administrativa autenticada, use `gcloud storage ls gs://conasemsmensageria-backups/backups/` para localizar o objeto confirmado, e `gcloud storage cp gs://conasemsmensageria-backups/backups/NOME.tar /diretorio/privado/backup.tar` para baixar. Compare SHA-256 com o recibo de upload (por exemplo, `shasum -a 256 backup.tar`); extraia em diretório privado novo e execute `backup_mensageria.py verificar` com a identidade age. Teste periodicamente a recuperação a partir da segunda cópia. Não dependa somente do recibo local; monitore o timer, alertas de custo e os objetos remotos. O alerta de faturamento não interrompe gastos. A retenção de 14 dias no servidor permanece independente e não é estendida por uma falha de upload; investigue rapidamente qualquer alerta para que backups locais não expirem antes de transferir.

## Serviço SMTP administrativo (v1.1)

O transporte SMTP utiliza TLS com validação do certificado e do hostname,
sem fallback para texto claro. A configuração é desabilitada por padrão.
A conta autenticada também é o remetente autorizado; cada envio é individual.
Não há dependência externa adicional nem acesso ao banco de produção.

Configure as variáveis MENSAGERIA_SMTP_* de deploy/.env.example no .env
local. Para Hostinger Email, use smtp.hostinger.com:465 com TLS implícito
(ssl), ou porta 587 com STARTTLS obrigatório (starttls). Execute os comandos
a partir da raiz do projeto, como o usuário do serviço, pelo atalho mpy:

    mpy scripts/email_smtp.py configurar-senha
    mpy scripts/email_smtp.py status
    mpy scripts/email_smtp.py verificar
    mpy scripts/email_smtp.py enviar-teste --destinatario seu-email@example.org --confirmar
    mpy scripts/testar_tudo.py --suite email_smtp

A senha é solicitada sem eco e gravada uma única vez em arquivo modo 600,
em diretório privado do usuário do serviço. Nunca coloque a senha no .env,
no Git, nos argumentos de comandos ou em logs. O comando verificar autentica
sem enviar mensagem; enviar-teste sem --confirmar apenas simula.

O aceite pelo servidor SMTP não confirma entrega na caixa do usuário.
Falhas de transmissão podem ter resultado incerto; não reenvie
automaticamente. Logs não incluem destinatário, assunto, corpo, credencial
ou resposta textual do servidor SMTP. A primeira etapa não ativa alertas
ou recuperação de senha, nem registra mensagens em banco.

O arquivo privado da senha SMTP não integra os snapshots atuais (que
incluem o banco, a configuração .env cifrada e a chave MFA). Recrie a
credencial em instalação ou recuperação autorizada, mantendo SMTP desativado
na homologação isolada. Os futuros fluxos de recuperação e alertas deverão
considerar o bloqueio de recuperação antes de enviar notificações externas.

## Monitoramento operacional e alertas (v1.1)

O serviço conasems-mensageria-monitor verifica a aplicação HTTPS, o
dispatcher, os timers e seus serviços, o espaço em disco, os backups
locais/externos e indicadores agregados do banco, sem efetuar disparos
WhatsApp, reiniciar serviços ou modificar dados da aplicação. Os backups
são avaliados por presença e idade (limite de oito horas), e a cópia
externa pelos recibos locais e pendências de upload de mais de 45 minutos.
Não há nova consulta ao bucket nem nova verificação integral criptográfica
a cada execução. O monitor não substitui a verificação externa de
disponibilidade: ele executa no próprio servidor.

A cada cinco minutos, as verificações registram transições em um banco
independente, /var/lib/conasems-mensageria-monitor/monitor.sqlite, criado
no StateDirectory do systemd. Incidentes críticos abrem na primeira
observação negativa; demais, após duas. Restabelecimentos requerem duas
observações positivas. Uma consulta indisponível não encerra incidentes.
Os eventos de cada ciclo são agrupados em até um e-mail. Falhas SMTP
explícitas têm intervalo de nova tentativa de 30 minutos; envio
interrompido ou incerto não é reenviado automaticamente. O histórico
permanece disponível para revisão e não inclui contatos, nomes de usuários,
IPs, conteúdo de mensagens ou credenciais. O histórico é local e não
integra ainda o backup principal da aplicação.

Configure o SMTP primeiro. Defina MENSAGERIA_ALERTS_TO como o endereço
administrativo no .env e MENSAGERIA_ALERTS_ENABLED=true quando pronto.
Capacidade e comprometimento mensal são informativos a partir de 90%;
o alerta de autenticação considera 10 falhas/bloqueios ou um travamento
em 15 minutos. Fonte de qualidade/capacidade: snapshot local da Meta.
Webhooks com mais de cinco minutos sem processamento são observados.
Não se envia e-mail se o bloqueio de recuperação estiver ativo.

    mpy scripts/monitorar_operacao.py verificar
    mpy scripts/testar_tudo.py --suite alertas_operacionais --suite email_smtp
    mpy scripts/monitorar_operacao.py testar-alerta
    sudo install -o root -g root -m 644 deploy/systemd/conasems-mensageria-monitor.service /etc/systemd/system/
    sudo install -o root -g root -m 644 deploy/systemd/conasems-mensageria-monitor.timer /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl start conasems-mensageria-monitor.service
    sudo systemctl enable --now conasems-mensageria-monitor.timer
    mpy scripts/monitorar_operacao.py status

A opção verificar é somente leitura e não envia e-mails. Status lê o
histórico local. O histórico também está disponível na interface administrativa; o destinatário de alertas é configurado no .env.

## Consulta administrativa de alertas operacionais

Em **Administração → Alertas**, apenas administradores ativos têm acesso às
verificações do monitor, aos incidentes ativos e ao histórico de abertura e
restabelecimento, com filtros por gravidade, situação do incidente e da notificação.
O painel usa o banco privado do monitor em modo somente leitura e não altera
estados, não reenvia e-mails e não executa sondagens.

A idade do último registro é comparada com 15 minutos (três ciclos previstos).
Registros ausentes, inconclusivos ou antigos não são apresentados como
confirmação de normalidade. A situação "Aceita pelo SMTP" indica aceitação
pelo servidor de e-mail, não entrega na caixa de entrada. Um e-mail pode
agrupar vários eventos; os totais referem-se a eventos notificados.

Teste isolado: `mpy scripts/testar_interface_alertas.py`. A implantação desta
interface não exige migração de banco nem alteração de configuração do
monitor. Reinicie somente o serviço web após instalar o código.

### Apresentação simplificada dos alertas

As verificações são agrupadas em infraestrutura, mensageria, segurança e
backups, e rotinas automáticas. Verde indica OK; vermelho indica problema;
os estados não verificado e não se aplica são neutros e nunca contam como OK.
A tabela de rotinas informa separadamente os agendamentos monitorados e o resultado
disponível de cada um. O histórico original é preservado. A página continua
somente de leitura e exclusiva do administrador.

O diagnóstico de acesso ao banco agora identifica a etapa da consulta e
causas SQLite conhecidas, sem expor texto bruto de exceções. Se o alerta
persistir, execute as sondagens com o usuário e as proteções do serviço, em
modo `verificar`, sem `--confirmar`; isso não envia e-mail nem altera o
histórico. SQLite em WAL pode necessitar dos arquivos auxiliares -wal e -shm
para consultar o banco: confirme a causa antes de alterar o isolamento
systemd. Não use immutable=1 em um banco de produção ativo. A unidade systemd permite escrita no diretório dos dados para os auxiliares WAL/SHM, mantém o arquivo principal montado somente para leitura e impede acesso à chave MFA; preserve essa configuração. O monitor usa conexão SQLite de leitura.

Para reduzir alertas transitórios no boot, o monitor é ordenado após Nginx, aplicação e dispatcher, e aguarda apenas o tempo restante até 120 segundos de uptime. A unidade tem timeout de 240 segundos. Os ciclos regulares não recebem espera adicional. O ajuste foi testado em execução normal e em testes isolados; confirme o comportamento no próximo reboot programado.

### Histórico consolidado por incidente

A consulta apresenta uma linha por incidente, pareando a abertura com o
restabelecimento seguinte da mesma verificação na ordem dos IDs dos eventos.
A duração corresponde ao intervalo entre os dois registros; para incidentes
em aberto, ao tempo desde a abertura até a consulta. Histórico incompleto
ou horários inconsistentes não geram duração presumida. Os detalhes e os
estados de notificação dos dois eventos são preservados; o filtro de
notificação considera qualquer um deles. A paginação conta incidentes.
Não há migração, exclusão de registros, envio de e-mails ou alteração do
estado do monitor. Teste: `mpy scripts/testar_interface_alertas.py`.

## Restauração supervisionada de backup (v1.1)

A ferramenta `scripts/restaurar_backup.py` automatiza a troca de banco e chave
MFA de uma **instalação existente, íntegra e compatível**. Não é um instalador
de desastre em servidor vazio nem uma ferramenta para recuperar banco corrompido.
Para migração de versão ou reconstrução integral, primeiro prepare uma instância
compatível e isolada. O banco suportado fica em `data/mensageria.db`, a chave
em `data/.admin_mfa.key`, e o limite desta rotina é de 4 GiB por banco.
A configuração atual (.env, credenciais SMTP/GCS, Nginx e systemd) é mantida,
exceto pelas flags de saída que são desligadas. O histórico do monitor, os
comprovantes de upload e outros estados externos ao SQLite principal não são
restaurados. O backup de segurança inclui a configuração anterior.

### Preparação e simulação

No Mac, com FileVault ligado, diretório 700, os dois scripts disponíveis e
identidade age guardada exclusivamente no Mac, execute:
```bash
umask 077
python3 backup_mensageria.py preparar <diretorio-backup> \
  --identidade ~/.config/conasems-backup/identity.key \
  --destino recuperacao-nova
python3 restaurar_backup.py empacotar recuperacao-nova \
  --destino pacote-restauracao.tar
```
O segundo comando escreve um TAR **não criptografado** (modo 600) contendo
somente o banco preparado, a chave MFA e seu manifesto. Não contém .env nem
a identidade age. Transfira-o somente por SCP/SSH para um diretório privado
em disco criptografado. Copie o SHA-256 exibido no Mac separadamente.
No servidor, na raiz da instalação:
```bash
sudo ./venv/bin/python scripts/restaurar_backup.py planejar \
  "$HOME/conasems-restauracao/pacote-restauracao.tar" --sha256 <sha256-do-Mac>
```
A simulação valida o pacote, a chave MFA, o banco candidato e as unidades
systemd sem parar serviços ou gravar na base de produção.

### Troca real — somente após teste em instância isolada e janela aprovada

Os comandos abaixo são de contingência, não fazem parte da instalação.
O plano não confirma compatibilidade exata de esquema até a parada dos
serviços e o snapshot original. Antes de promover, confirme que nenhuma
campanha está em envio, tenha um backup recente autenticado fora do servidor,
registre o estado dos envios após a data escolhida e combine a indisponibilidade.
Verifique os acessos, espaço livre, versão e configuração.
```bash
sudo ./venv/bin/python scripts/restaurar_backup.py promover \
  "$HOME/conasems-restauracao/pacote-restauracao.tar" --sha256 <sha256-do-Mac> --confirmar
sudo ./venv/bin/python scripts/restaurar_backup.py status
```
A rotina instala condições persistentes de manutenção nas unidades conhecidas,
interrompe timers e serviços, verifica ausência de processos com o banco aberto,
faz snapshot consistente e backup de segurança com age, compara esquemas e
substitui banco e chave MFA. O estado e o backup cifrado ficam em
`/var/lib/conasems-mensageria-restauracao/`. A troca dos dois arquivos é
individualmente atômica; a trava impede que os serviços usem um par incompleto.
Os serviços continuam parados; não inicie manualmente.

Se a troca não puder ser concluída, antes de qualquer tentativa de retomada:
```bash
sudo ./venv/bin/python scripts/restaurar_backup.py reverter --confirmar
sudo ./venv/bin/python scripts/restaurar_backup.py status
```
A reversão mantém as saídas desligadas. Após verificar resultado, contagens e
configuração:
```bash
sudo ./venv/bin/python scripts/restaurar_backup.py retomar --confirmar
```
Retoma apenas os serviços/timers que estavam ativos, exceto o dispatcher.
Em uma recuperação promovida, o bloqueio de envio da preparação permanece.
O monitor e o SMTP permanecem desabilitados para notificações, assim como
as respostas do atendimento e o dispatcher (flags no .env). Considere o
histórico da Meta posterior ao backup, consentimentos, mensagens, capacidade,
tentativas incertas e financeiro. Reconciliar antes de liberar a recuperação
com o procedimento separado já documentado (recuperacao_backup.py).
Não há reativação automática de disparos. Se o estado indicar uma retomada
interrompida, não execute reversão para o snapshot antigo: novos eventos
podem ter chegado. Verifique as unidades e reconcilie.

Após retomada bem-sucedida, a ferramenta remove somente as cópias em claro
geradas no diretório da operação, preservando o backup cifrado. Apague depois
da validação o TAR privado transferido e a cópia preparada no Mac, quando
não forem mais necessários; não exclua o backup cifrado nem a identidade.
A remoção lógica não garante apagamento físico de dados em SSD.
O comando de teste utiliza banco e segredos sintéticos e systemd simulado:
`mpy scripts/testar_tudo.py --suite restauracao_backup`.

## Provisionamento de servidor novo (v1.1)

O script `scripts/instalar_plataforma.py` foi preparado para Debian 13 com systemd,
em uma máquina dedicada, ainda sem Mensageria e sem outros sites Nginx.
Não é um atualizador de produção nem um instalador multi-instância. Requer
repositório confiável e commitado em `/opt/conasems.mensageria`, pertencente
ao mantenedor não root. Não use em uma máquina que já contém os dados reais.
Dependências são resolvidas segundo setup.py e os arquivos requirements;
não constituem uma reprodução bit a bit nem uma auditoria de vulnerabilidades.
O teste integral em máquina nova deve preceder qualquer uso de contingência.

### 1. Preparação (somente no novo servidor)

Crie um usuário de manutenção com sudo e habilite o acesso SSH por chave
pública. Não transfira a chave privada do Mac para o servidor. Se o repositório
for privado, use um Git bundle proveniente de um commit conhecido ou uma chave
de deploy somente de leitura, dedicada à nova máquina.

```bash
sudo apt-get update
sudo apt-get install -y git python3
sudo install -d -m 750 -o "$(id -un)" -g "$(id -gn)" /opt/conasems.mensageria
# Com bundle Git já transferido para a home do mantenedor:
git clone --branch main "$HOME/conasems-mensageria.bundle" /opt/conasems.mensageria
cd /opt/conasems.mensageria
git remote set-url origin git@github.com:lflrocha/conasems.mensageria.git
git status --short
```

Defina um domínio que pertença exclusivamente à nova instância (não utilize
o domínio de produção durante a homologação). O exemplo abaixo é um
placeholder, a ser substituído por um domínio real antes de publicar HTTPS.

```bash
dominio=homologacao.example.org
sudo python3 scripts/instalar_plataforma.py planejar --dominio "$dominio" --operador "$(id -un)"
```

O planejamento não cria arquivos nem inicia serviços. Se `pode_instalar`
for falso, revise os bloqueios; não force a instalação. O comando seguinte é
exclusivo do servidor novo, após planejamento aprovado:

```bash
sudo python3 scripts/instalar_plataforma.py instalar --dominio "$dominio" --operador "$(id -un)" --confirmar
sudo python3 scripts/instalar_plataforma.py status
curl -fsS http://127.0.0.1:8091/health
```

O instalador prepara os pacotes Debian, usuário e grupo de serviço, venv da
aplicação, venv isolado de Google Cloud e venv de auditoria, permissões de código e dados, .env
com segredos locais aleatórios e credenciais externas vazias, SQLite vazio com
migrações e chave MFA, testes automatizados, unidades systemd e Nginx.
Apenas Gunicorn (loopback) e Nginx HTTP (503 fora do desafio ACME) são iniciados.
Worker, dispatcher, backup, upload, sincronizações e monitor permanecem
inativos. As flags de saída, atendimento, SMTP e alertas começam desligadas.
Não há bootstrap da capacidade, cadastro de administrador, importação de
contatos, carga de campanhas nem qualquer disparo.

Se a fase for incompleta, o script não tenta reinstalar por cima ou apagar os
arquivos. Consulte o status e os logs; em VM descartável, refaça a instalação
em uma máquina limpa. O registro da fase fica protegido em
`/etc/conasems-mensageria/instalacao.json`.

### 2. HTTPS e primeiro administrador

No DNS, associe um registro A do domínio reservado de homologação ao IPv4
público da nova máquina. Nesta primeira versão, o instalador exige DNS direto
e somente IPv4 (não CDN, NAT ou AAAA). Libere as portas TCP 80 e 443 e mantenha
8091 acessível apenas em loopback. Quando o DNS estiver correto:

```bash
sudo python3 scripts/instalar_plataforma.py publicar-https --email seu-email@example.org --confirmar
curl -fsS "https://$dominio/health"
```

Certbot solicita certificado por webroot; após validar o Nginx, configura
redirecionamento HTTP/HTTPS, limites HTTP, proxy local e renovação automática.
O comando não ativa envio ou processamento de mensagens. Eventual falha depois
do pedido de certificado mantém o certificado para inspeção e tenta fechar a
publicação; estado incompleto exige revisão manual.

Para uma instalação sem restauração, crie o primeiro administrador apenas após
a validação das dependências e do HTTPS:

```bash
sudo -u mensageria ./venv/bin/python scripts/usuarios.py criar admin --nome "Administrador" --perfil admin --operador instalacao
```

Cadastre MFA na interface e verifique o login. Para restauração, não crie um
novo usuário antes do teste de recuperação; as contas originais estão no backup.

### 3. Configurações externas e recuperação

A identidade privada age deve ficar fora do servidor. Para o teste de backup
local, utilize o destinatário **público** age, em um arquivo de texto.
A configuração isolada de backup não inicia nenhum serviço.

```bash
sudo python3 scripts/instalar_plataforma.py configurar-backups --destinatario-age "$HOME/recipient.txt" --confirmar
```

A opção `--credencial-gcs` aceita somente a credencial privada da conta de
upload já definida para conasemsmensageria-backups, com modo 600. Não forneça
a credencial real à instância de homologação; o bucket existente é de produção.
Não copie .env, tokens Meta, senha SMTP nem a chave de descriptografia age.
Para produção futura, configure credenciais e remetente pelos procedimentos
administrativos já descritos, valide webhook, limites e qualidade Meta,
consentimentos, tarifas, orçamento, SMTP e destino de backup. Ative worker,
dispatcher e timers somente em procedimento acompanhado após validar
configuração, estado operacional e reconciliação. Nenhum desses passos
é executado pelo provisionamento inicial.

A ferramenta de restauração supervisionada exige um esquema SQLite
compatível com o existente e a recuperação mantém disparos bloqueados.
A base recém-criada e o histórico de alterações de um banco migrado podem
ter DDL diferente; é necessário testar a compatibilidade e a promoção
com backup real em ambiente isolado antes de declarar a recuperação integral
homologada. O instalador não executa essa troca.

### Testes

```bash
mpy scripts/testar_tudo.py --suite instalacao_plataforma --suite base_nova
```

As suítes utilizam configurações sintéticas, diretórios temporários e comandos
externos simulados; não executam apt, systemd real, emissão TLS ou upload GCS.
A segunda suíte cria um SQLite vazio real e uma chave MFA descartável, sem
utilizar informações de produção. Em seguida, execute a suíte completa e
homologue o provisionamento em VM separada.

## Recuperação de senha por e-mail (v1.1)

O link de recuperação fica disponível na tela de login apenas quando a função
e o SMTP estão habilitados e a origem HTTPS canônica é válida. A solicitação
recebe o nome de usuário (não um destinatário arbitrário). Somente contas
ativas com e-mail cadastrado e válido sintaticamente podem receber o link.
Antes de habilitar, o administrador deve confirmar a titularidade e a
correção dos endereços de e-mail das contas ativas; o cadastro histórico
não comprova posse da caixa postal.

A resposta HTTP não confirma a existência da conta. A entrega é assíncrona,
uma solicitação por minuto, em unidade systemd separada do worker de mensagens.
O token aleatório de 256 bits vence 15 minutos após a solicitação, pode ser
utilizado uma única vez e está vinculado à versão da conta. No banco só são
gravados o HMAC e, enquanto o e-mail aguarda envio, um criptograma AES-GCM
com chave derivada do segredo administrativo. O criptograma é removido
antes de abrir a conexão SMTP; nenhuma tentativa interrompida ou incerta é
reenviada automaticamente. O aceite do SMTP não comprova entrega. A fila
não contém senha, destinatário explícito nem corpo de e-mail.

A página do link redireciona para uma URL limpa e usa cookie de sessão
administrativa seguro, com grant de recuperação que não equivale a login.
O GET não consome o token; o POST requer CSRF, senha de 12 a 128 caracteres
e confirmação. O reset revoga sessões e desafios de autenticação pendentes;
preserva fatores, tentativas, resets e códigos de recuperação MFA. A próxima
entrada exige senha nova e o MFA conforme o perfil e a configuração existentes.
A recuperação não substitui a recuperação administrativa de MFA pelo terminal.
O link não deve ser compartilhado ou colado em logs, tickets ou conversas.

Limites persistentes: até 5 solicitações por IP e 12 no total, considerando
a janela atual e anterior de 15 minutos; até 10 submissões de redefinição
por IP e 60 no total nas mesmas janelas. Links válidos não são substituídos
por novas solicitações; falhas definitivas têm intervalo mínimo de 5 minutos
antes de uma nova solicitação (salvo alteração da versão da conta).
O uso do recurso e o resultado de envio são registrados em auditoria sem
token, senha, conteúdo ou endereço de e-mail. O monitor inclui o timer
quando o recurso estiver habilitado. As falhas definitivas ou incertas da
rotina são registradas; consulte também o journal da unidade e a auditoria.

### Migração e ativação

Primeiro execute as suítes em banco descartável e faça backup criptografado:

```bash
mpy scripts/testar_tudo.py --suite recuperacao_senha --suite mfa --suite sessoes --suite seguranca_http --suite backup --suite instalacao_plataforma --suite base_nova --suite alertas
sudo systemctl start conasems-mensageria-backup.service
mpy scripts/migrar_recuperacao_senha.py
mpy scripts/migrar_recuperacao_senha.py --confirmar
```

Confira os endereços cadastrados na administração, o remetente SMTP
existente e a configuração no arquivo privado .env, sem copiar senhas
para o terminal. Adicione ou ajuste (sem duplicar as chaves):

```dotenv
MENSAGERIA_PASSWORD_RESET_ENABLED=true
MENSAGERIA_PUBLIC_BASE_URL=https://mensageria.beat-ti.com.br
```

Mantenha o SMTP existente habilitado e use somente o domínio canônico
da sua instância. Instale o novo serviço e timer (não precisa mudar Nginx).
O instalador de servidor novo contempla as 17 unidades, mas mantém o
recurso e o timer desabilitados até ativação expressa.

```bash
sudo install -m 644 -o root -g root deploy/systemd/conasems-mensageria-password-reset.service /etc/systemd/system/
sudo install -m 644 -o root -g root deploy/systemd/conasems-mensageria-password-reset.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify /etc/systemd/system/conasems-mensageria-password-reset.service /etc/systemd/system/conasems-mensageria-password-reset.timer
sudo systemctl restart conasems-mensageria.service
sudo systemctl enable --now conasems-mensageria-password-reset.timer
```

Acesse a tela de login em janela privativa, faça a solicitação para uma conta
de teste com caixa postal sob seu controle, aguarde até a próxima execução
do timer (mais o tempo SMTP) e redefina a senha. Confirme o bloqueio do link
reutilizado, o login com nova senha/MFA e a revogação das sessões antigas.
Evite testar a única conta administrativa antes de verificar os códigos
de recuperação MFA e o acesso ao terminal. O procedimento de contingência
já existente em scripts/usuarios.py é mantido. Para desabilitar o recurso,
defina MENSAGERIA_PASSWORD_RESET_ENABLED=false, reinicie o serviço web
e desabilite o timer; isso não altera senhas nem fatores MFA.

Na preparação de backup para recuperação, as solicitações pendentes e seus
limites são eliminados, inclusive de snapshots que contenham a nova fila.
A preparação de snapshots antigos continua possível; a promoção permanece
condicionada à compatibilidade exata de esquema. A restauração desliga
também a flag de recuperação de senha e coloca a nova dupla de unidades
sob a trava persistente de manutenção. A função de envio e consumo também
respeita o bloqueio do banco recuperado. Atualize as cópias dos dois scripts
de backup/restauração utilizadas no Mac e gere um novo backup após a migração.
A homologação integral em servidor novo fica para após a versão 1.2.

## Indexação e rastreamento (v1.1)

A aplicação privada publica `/robots.txt` na raiz, sem exigir login:

```text
User-agent: *
Disallow: /
```

A regra solicita a todos os rastreadores que respeitem o protocolo, inclusive
mecanismos de busca e rastreadores automatizados de IA, que não rastreiem
nenhum caminho. As respostas HTTP da aplicação Flask (inclusive erros)
também recebem `X-Robots-Tag: noindex, nofollow, nosnippet, noarchive`.
Não há bloqueio por User-Agent que possa impedir integrações legítimas.

Essas diretivas não são mecanismos de controle de acesso. Robôs que não
respeitam o protocolo podem ignorá-las; agentes acionados por usuários
também podem ter comportamento diferente. URLs já conhecidas pelos
buscadores podem continuar aparecendo sem conteúdo, porque o bloqueio
de rastreamento impede a leitura do cabeçalho noindex. A proteção real
dos dados continua sendo responsabilidade da autenticação, permissões,
MFA e demais controles de segurança.

Não há migração, dependência nova ou alteração no Nginx. O cabeçalho
é aplicado às respostas Flask, não às respostas geradas diretamente
pelo proxy. No domínio legado, o robots.txt segue o redirecionamento
existente para o domínio canônico.

```bash
mpy scripts/testar_tudo.py --suite indexacao --suite seguranca_http
sudo systemctl restart conasems-mensageria.service
curl -fsS https://mensageria.beat-ti.com.br/robots.txt
curl -fsSI https://mensageria.beat-ti.com.br/admin/login | grep -i '^x-robots-tag:'
curl -fsS https://mensageria.beat-ti.com.br/health
```

## Monitoramento de atualizações de pacotes (v1.1)

Em Administração / Atualizações, apenas administradores ativos consultam o
snapshot de versões. Não há execução de comandos pela interface, acesso
root, alteração de dados da aplicação, atualização automática ou instalação
de pacotes pelo monitor.

A coleta diária às 07h (horário do servidor) consulta exclusivamente os
pacotes Debian instalados com candidatos de atualização que correspondem a
`deploy/updates-debian.txt` (nome exato ou prefixo seguido de *). O APT
consulta o cache local; não executa apt update. O painel informa quando
o registro periódico de atualização das listas é ausente ou antigo.
O canal trixie-security/stable-security é separado dos demais; esse rótulo
se baseia no nome da suite APT, não é confirmação de CVE ou da origem oficial.
Correções também podem estar incluídas nas atualizações regulares.

Os dois ambientes Python da aplicação e do backup são consultados no PyPI,
ignorando configuração de pip e instalações editáveis para a lista de
versões; os nomes dos pacotes consultados podem ser enviados ao PyPI.
O pip-audit usa um terceiro venv dedicado; ele examina os dois ambientes
pelo caminho site-packages, sem instalar nem corrigir dependências. Exibe
identificadores, versões de correção quando informadas e pacotes omitidos.
A indisponibilidade do auditor não impede a lista de atualizações.
Ausência de achados não é comprovação da segurança do sistema.

Instale as unidades systemd e habilite o timer após validar o código.
O provisionamento novo cria também o ambiente de auditoria, como o mantenedor,
e valida leitura/execução pelo usuário mensageria, sem ativação automática das unidades.
Para instalar o auditor no servidor atual, use um venv dedicado em
/opt/conasems-mensageria-audit-venv, legível pelo usuário mensageria.
Não modifique os venvs da aplicação ou do backup.

```bash
sudo install -d -o lflrocha -g mensageria -m 0755 /opt/conasems-mensageria-audit-venv
python3 -m venv /opt/conasems-mensageria-audit-venv
/opt/conasems-mensageria-audit-venv/bin/python -m pip install pip-audit
sudo setfacl -R -P -m u:mensageria:rX /opt/conasems-mensageria-audit-venv
sudo -u mensageria /opt/conasems-mensageria-audit-venv/bin/python -I -m pip_audit --version
sudo install -o root -g root -m 0644 deploy/systemd/conasems-mensageria-updates.service /etc/systemd/system/
sudo install -o root -g root -m 0644 deploy/systemd/conasems-mensageria-updates.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now conasems-mensageria-updates.timer
sudo systemctl start conasems-mensageria-updates.service
sudo journalctl -u conasems-mensageria-updates.service -n 50 --no-pager
```

A coleta pode demorar alguns minutos. Para obter novas informações APT,
execute em momento apropriado, como administrador:

```bash
sudo apt-get --error-on=any update && \
  sudo install -o root -g root -m 0644 /dev/null \
    /var/lib/apt/periodic/conasems-mensageria-update-success-stamp
```

Isso apenas renova listas, não instala atualizações. O marcador exclusivo
do Mensageria registra a conclusão bem-sucedida da consulta manual; o
monitor também aceita o marcador periódico padrão do APT. Não confunda
a data de listas baixadas com confirmação de sucesso de todos os repositórios.
A auditoria une resultados com mesmo pacote normalizado, versão e
identificador, preservando as versões corretivas informadas. Se uma auditoria
falhar, o resultado parcial continua disponível e a unidade sinaliza falha.
Não execute upgrade indiscriminado no servidor compartilhado. O painel sinaliza dados históricos, falhas e pacotes não
planificados sem confundi-los com zero atualizações.

Testes: `mpy scripts/testar_tudo.py --suite atualizacoes --suite permissoes --suite instalacao_plataforma --suite restauracao_backup`.

### Manutenção de dependências e reinicialização

Em 25/12/2026, a manutenção do ambiente de produção atualizou o kernel Debian (kernel em execução confirmado: `6.12.122+deb13-amd64`), o pip do ambiente de backup e os pacotes idna, phonenumbers, urllib3 e ReportLab da aplicação. A atualização do ReportLab foi validada com relatórios de teste; o requisito correspondente deve permanecer coerente com a versão instalada (`reportlab>=5.1.3,<6`). A consulta posterior não listou atualizações disponíveis nos três ambientes consultados nem vulnerabilidades no ambiente de backup. A auditoria da aplicação ainda registrava Pillow 13.0.0, CVE-2026-137940, sem versão corretiva informada. É um risco residual a acompanhar; ausência de importação direta no código não comprova ausência de exposição indireta.

Não trate a consulta de versões como autorização para instalar pacotes. Simule atualizações APT específicas e avalie dependências e impactos nos demais serviços. Para dependências Python, utilize o venv correto, execute `pip check` e os testes de regressão. Antes de atualizar o kernel ou reiniciar o servidor compartilhado, confirme backup, ausência de envios em andamento, serviços habilitados e janela de manutenção. Após o reboot:

```bash
uname -r
sudo systemctl --failed
curl -fsS https://mensageria.beat-ti.com.br/health
mpy scripts/status_dispatcher.py
mpy scripts/fila.py estatisticas
mpy scripts/backup_externo.py status
mpy scripts/monitorar_operacao.py status
systemctl list-timers --all | grep mensageria
```

Compare também os serviços das outras aplicações hospedadas e preserve os kernels anteriores até validar a estabilidade. Não execute reboot apenas para testar a documentação.

## Validação automatizada da versão 1.1.0

Execução realizada em 25/12/2026:

- 73 suítes aprovadas de 73.
- 415 testes aprovados de 415.
- Nenhuma falha, erro ou teste ignorado.
- Tempo total: 43,900 segundos.

A homologação integral da instalação e da restauração
em um novo servidor permanece planejada para o final
da versão 1.2.

## 24. Interface e usabilidade (v1.2)

### Administração de usuários

A página de usuários apresenta listas separadas de contas
ativas e inativas, com os respectivos quantitativos.

A desativação revoga o acesso, preservando o cadastro
e o histórico de auditoria. A reativação é realizada
pela edição do cadastro administrativo.

### Responsividade e navegação mobile

- Menu hambúrguer em telas de até 900 pixels.
- Navegação acessível por teclado e dispositivos de toque.
- Adaptação de formulários, tabelas, painéis e relatórios.
- Preservação das permissões individuais de acesso.
- Reserva antecipada das dimensões do logotipo para evitar
  deslocamentos durante o carregamento da página.

### Cache de arquivos estáticos

O cache é aplicado exclusivamente a uma lista explícita
de arquivos CSS, JavaScript e imagens da interface.

Os recursos recebem identificadores derivados do conteúdo.

- Recursos com versão válida: cache privado por sete dias,
  com diretiva immutable.
- Recursos sem versão: revalidação pelo navegador.
- Versões inválidas: no-store.
- Páginas administrativas, dados pessoais, exportações
  e respostas dinâmicas: no-store.

As requisições estáticas não renovam desnecessariamente
o cookie de sessão.

Não é necessário configurar cache compartilhado no Nginx.

### Manual de utilização

O manual oficial encontra-se no menu lateral da aplicação,
na opção Manual de utilização.

Disponível aos quatro perfis autenticados:
Administrador, Gestor, Atendente e Consulta.

O documento é apresentado em uma nova aba e não está
publicamente disponível como arquivo estático.

Arquivo:
src/conasems/mensageria/admin/Manual_Conasems_Mensageria_v1.2.pdf

Rota autenticada: /admin/manual

### Testes de regressão da versão 1.2

Executar a bateria completa:

    mpy scripts/testar_tudo.py

Executar as suítes específicas:

    mpy scripts/testar_tudo.py --suite cache_estatico
    mpy scripts/testar_tudo.py --suite menu_mobile
    mpy scripts/testar_tudo.py --suite responsividade
    mpy scripts/testar_tudo.py --suite manual_interface
    mpy scripts/testar_tudo.py --suite usuarios_interface
    mpy scripts/testar_tudo.py --suite seguranca_http
    mpy scripts/testar_tudo.py --suite permissoes

## 25. Redefinição administrativa do MFA (v1.2.1)

A versão 1.2.1 acrescenta a redefinição administrativa
da autenticação multifator.

A funcionalidade está disponível em Administração,
Usuários, Editar usuário, exclusivamente para
o perfil Administrador.

### Controles de segurança

- Confirmação da senha do administrador.
- Validação de um novo código TOTP do administrador.
- Confirmação explícita da operação.
- Revogação das sessões do usuário.
- Invalidação do autenticador e dos códigos anteriores.
- Código de recadastro de uso único, válido por 15 minutos.
- Registro da operação na auditoria administrativa.
- Notificação por e-mail sem exposição do código.
- Preservação da senha e das permissões do usuário.
- Manutenção da obrigatoriedade do MFA por perfil.
- Recuperação da própria conta administrativa pelo
  procedimento de emergência no terminal.

### Migração

Para atualizar uma instalação existente:

    mpy scripts/mfa.py migrar
    mpy scripts/mfa.py migrar --confirmar

A migração cria a estrutura de notificações sem remover
os fatores MFA existentes.

### Testes automatizados

- 82 suítes aprovadas.
- 457 testes aprovados.
- Nenhuma falha, erro ou teste ignorado.
- Tempo registrado: 51,631 segundos.

A homologação integral da instalação e restauração
em servidor independente permanece pendente.

## 26. Automação das consultas de pacotes (v1.2.2)

A versão 1.2.2 automatiza a atualização das listas APT
e permite solicitar consultas de pacotes pela interface
administrativa.

### Agendamentos

| Horário | Atividade |
|---|---|
| 00h00 | Atualização das listas APT |
| 07h00 | Consulta de versões e vulnerabilidades |
| Sob demanda | Consulta solicitada pelo administrador |

A atualização das listas APT não instala pacotes.
A instalação de atualizações permanece exclusivamente manual.

### Unidades systemd

- conasems-mensageria-apt-update.service
- conasems-mensageria-apt-update.timer
- conasems-mensageria-updates.service
- conasems-mensageria-updates.timer
- conasems-mensageria-updates.path

As novas unidades integram o instalador automatizado,
o procedimento de restauração e o monitor operacional.

### Consulta pela interface

A opção Consultar agora está disponível em
Administração, Atualizações, exclusivamente para
administradores autenticados.

O acionamento ocorre por uma unidade systemd do tipo path,
sem execução de sudo pela interface e sem elevação
dos privilégios do usuário de serviço.

São aplicados:

- Proteção CSRF.
- Registro na auditoria administrativa.
- Intervalo mínimo de cinco minutos entre solicitações.
- Bloqueio de consultas simultâneas.
- Isolamento do serviço de consulta.
- Bloqueio de acesso ao banco, credenciais e backups.
- Monitoramento de falhas dos serviços.
- Alerta para listas APT desatualizadas há mais de 48 horas.

### Testes de regressão

Validação realizada em 29/12/2026:

- 84 suítes aprovadas.
- 465 testes aprovados.
- Nenhuma falha, erro ou teste ignorado.
- Tempo total: 52,340 segundos.

A homologação integral da instalação e restauração
em servidor independente permanece pendente.

### Proteção do rodízio de backups (v1.2.3)

- Geração automática de backups criptografados a cada seis horas.
- Retenção local de 14 dias, preservando no mínimo três backups.
- Retenção de 90 dias no Google Cloud Storage.
- Exclusão local condicionada à integridade do backup e à
  existência de comprovante válido e recente de upload.
- Margem de segurança de sete dias em relação à expiração
  prevista da cópia externa.
- Preservação de backups sem confirmação de envio, com
  inconsistências ou comprovantes inválidos.
- Adiamento do rodízio durante a execução do serviço de upload.
- Monitoramento de backups antigos sem confirmação externa,
  com registro de incidentes e notificações por e-mail.
- Nenhuma alteração nas permissões da conta de serviço do
  Google Cloud.

O rodízio utiliza comprovantes locais de transferência,
sem consultar diretamente a existência atual dos objetos
no bucket.

