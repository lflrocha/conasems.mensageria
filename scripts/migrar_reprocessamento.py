from conasems.mensageria.services.campaign_retries import migrate

if __name__=="__main__":
    migrate()
    print("Migração do reprocessamento concluída. Nenhum envio ou registro original alterado.")
