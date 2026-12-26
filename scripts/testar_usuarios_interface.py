"""Renderização da listagem de usuários ativos e inativos (sem banco nem rede)."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from pathlib import Path
import unittest

from jinja2 import Environment, DictLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1] / "src/conasems/mensageria/admin/templates"


class Tests(unittest.TestCase):
    def setUp(self):
        names = ("users/index.html", "users/form.html", "components/admin_tabs.html")
        templates = {name: (ROOT / name).read_text(encoding="utf-8") for name in names}
        templates["base.html"] = "{% block content %}{% endblock %}"
        self.env = Environment(loader=DictLoader(templates), undefined=StrictUndefined,
                               autoescape=True)
        self.env.filters.update(br_integer=lambda n: format(n, ",d").replace(",", "."),
                                local_datetime=lambda n: n or "—")
        self.env.globals.update(
            url_for=lambda endpoint, **kw: "/" + endpoint + ("/" + str(kw["user_id"]) if "user_id" in kw else ""),
            has_permission=lambda user, permission: True,
            csrf_token=lambda: "synthetic",
            current_user=None,
            request={"endpoint": "admin.users"},
            role_labels={"admin": "Administrador", "operator": "Atendente", "manager": "Gestor", "viewer": "Consulta"},
        )

    @staticmethod
    def item(id, name, active, role="operator", **extra):
        return dict(id=id, username=f"fixture{id}", name=name, active=active,
                    role=role, reply_enabled=True, mfa_enrolled=True,
                    mfa_reset_pending=False, last_login_at="25/12/2026", **extra)

    def render(self, users):
        return self.env.get_template("users/index.html").render(
            users=users, reply_config={"enabled":True,"staff":False,"test":False})

    @staticmethod
    def groups(html):
        return html.split('aria-labelledby="usuarios-ativos"',1)[1].split('aria-labelledby="usuarios-inativos"',1)

    def test_partition_order_counts_and_links(self):
        html = self.render([self.item(3,"Ana Inativa",0), self.item(1,"Bia Ativa",1),
                            self.item(2,"Caio Ativo",1)])
        active, inactive = self.groups(html)
        self.assertIn("Usuários ativos (2)", active)
        self.assertIn("Usuários inativos (1)", inactive)
        self.assertLess(active.index("Bia Ativa"), active.index("Caio Ativo"))
        self.assertNotIn("Ana Inativa", active)
        self.assertNotIn("Bia Ativa", inactive)
        self.assertEqual(html.count("Ana Inativa"), 1)
        self.assertIn('href="/admin.user_edit/3">Editar / reativar', inactive)
        self.assertIn('href="/admin.user_sessions/3"', inactive)
        self.assertIn("25/12/2026", inactive)
        self.assertNotIn("Concedida", inactive)
        self.assertIn("Concedida", active)
        self.assertEqual(html.count("Respostas na aplicação:"),1)

    def test_empty_groups(self):
        active,inactive=self.groups(self.render([]))
        self.assertIn("Usuários ativos (0)",active)
        self.assertIn("Nenhum usuário ativo.",active)
        self.assertIn("Usuários inativos (0)",inactive)
        self.assertIn("Nenhum usuário inativo.",inactive)
        active,inactive=self.groups(self.render([self.item(1,"Exclusivo",1)]))
        self.assertIn("Exclusivo",active)
        self.assertIn("Nenhum usuário inativo.",inactive)

    def test_role_status_and_escaping(self):
        item=self.item(1,"<script>teste</script>",1,role="viewer")
        item.update(mfa_enrolled=False,reply_enabled=True)
        active,inactive=self.groups(self.render([item]))
        self.assertIn("&lt;script&gt;teste&lt;/script&gt;", active)
        self.assertNotIn("<script>teste</script>",active)
        self.assertIn("Facultativo",active)
        self.assertIn("Não autorizado",active)

    def test_edit_form_preserves_controls(self):
        item=self.item(3,"Conta inativa",0,email="",session_version=2)
        item["reply_enabled"]=False
        html=self.env.get_template("users/form.html").render(item=item,creating=False)
        self.assertIn('name="active" value="1" >',html)
        self.assertIn('name="version" value="2"',html)
        self.assertIn('name="csrf_token" value="synthetic"',html)
        item["active"]=1
        html=self.env.get_template("users/form.html").render(item=item,creating=False)
        self.assertIn('name="active" value="1" checked',html)
