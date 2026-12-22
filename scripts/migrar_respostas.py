from conasems.mensageria.services.inbox_replies import migrate

if __name__ == "__main__":
    migrate()
    print("Migração de respostas concluída. Mensagens e campanhas preservadas.")
