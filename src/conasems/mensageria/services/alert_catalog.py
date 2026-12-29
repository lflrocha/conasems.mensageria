"""Nomes e descrições operacionais compartilhados pelo monitor e pelo painel."""

# Ordem fixa para a interface; as chaves persistidas e o histórico são preservados.
GROUPS = (
    ("Infraestrutura", (
        ("https", "Acesso à plataforma (HTTPS)", "Disponibilidade da aplicação pelo endereço público."),
        ("web_service", "Serviço da aplicação", "Processo que atende o site e recebe os webhooks."),
        ("database", "Banco de dados", "Acesso de leitura ao SQLite pelo monitor."),
        ("disk_data", "Espaço em disco — dados", "Mínimo de 10% e 1 GB livres."),
        ("monitor_checks", "Verificações do monitor", "Identifica consultas que não puderam ser concluídas."),
    )),
    ("Mensageria", (
        ("dispatcher", "Processo de envio de mensagens", "Dispatcher e seu sinal de funcionamento."),
        ("uncertain", "Envios sem confirmação de resultado", "Envios sem resposta definitiva da API ou presos em processamento; não inclui espera por entrega ou leitura."),
        ("webhook", "Processamento de eventos da Meta", "Eventos recebidos que continuam sem processamento após 5 minutos."),
        ("meta", "Qualidade da conta e limites da Meta", "Qualidade verde e atualização recente dos limites."),
        ("capacity", "Capacidade de envio em 24 horas", "Uso da capacidade operacional; alerta a partir de 90%."),
        ("budget", "Orçamento mensal", "Comprometimento do orçamento; alerta a partir de 90%."),
    )),
    ("Segurança e backups", (
        ("login", "Falhas de login e bloqueios de acesso", "Dez ou mais falhas ou um bloqueio registrado nos últimos 15 minutos."),
        ("backup_local", "Backup local criptografado", "Existência de uma cópia completa publicada nas últimas 8 horas."),
        ("backup_cloud", "Cópia dos backups no Google Cloud", "Comprovantes locais de upload, sem consultar o bucket."),
        ("disk_backup", "Espaço em disco — backups", "Mínimo de 10% e 1 GB livres."),
    )),
    ("Rotinas automáticas", (
        ("timers", "Serviços agendados", "Agendamentos e resultado das últimas execuções."),
    )),
)
LABELS = {key: label for _, rows in GROUPS for key, label, _ in rows}
SCHEDULES = {
    "limits": ("Sincronização dos limites da Meta", "A cada 5 min: atualiza capacidade e qualidade da conta."),
    "templates": ("Sincronização de templates", "A cada 5 min: atualiza os modelos e suas situações na Meta."),
    "analytics": ("Atualização dos indicadores de cliques", "A cada 30 min: consulta os indicadores agregados dos templates."),
    "backup": ("Geração de backup criptografado", "A cada 6 h: cria a cópia local do banco e arquivos necessários."),
    "backup-upload": ("Envio de backup ao Google Cloud", "A cada 15 min: transfere as cópias criptografadas."),
    "apt-update": ("Atualização das listas APT", "Diariamente às 00h: atualiza os índices do Debian, sem instalar pacotes."),
    "updates": ("Consulta de atualizações e vulnerabilidades", "Diariamente às 07h: consulta versões disponíveis e auditorias de dependências."),
    "password-reset": ("E-mails de recuperação de senha", "A cada minuto: processa solicitações de senha."),
}
