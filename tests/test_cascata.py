import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cascata  # noqa: E402

A = {"provedor": "ollama", "id": "a"}
B = {"provedor": "nvidia", "id": "b"}
C = {"provedor": "openrouter", "id": "c"}


class TestEstimativa(unittest.TestCase):
    def test_tarefa_pequena_nao_compensa(self):
        self.assertFalse(cascata.estimar_custo(300, 200)["compensa"])

    def test_tarefa_grande_compensa(self):
        r = cascata.estimar_custo(40_000, 8_000, subtarefas=4)
        self.assertTrue(r["compensa"])
        self.assertGreater(r["economia"], 0.5)

    def test_muitas_subtarefas_pequenas_nao_compensa(self):
        self.assertFalse(cascata.estimar_custo(2_000, 1_000, subtarefas=10)["compensa"])


class TestHardware(unittest.TestCase):
    def test_recomendacoes(self):
        self.assertEqual(cascata.recomendar_local(64, 24, False), "nemotron-3-nano:30b")
        self.assertEqual(cascata.recomendar_local(16, 0, False), "nemotron-3-nano:4b")
        self.assertEqual(cascata.recomendar_local(36, 0, True), "nemotron-3-nano:30b")
        self.assertIsNone(cascata.recomendar_local(4, 0, False))


class TestRecomendacao(unittest.TestCase):
    def test_codigo_usa_modelo_de_codigo(self):
        self.assertEqual(cascata.recomendar_modelos(16, 0, False, "codigo"),
                         ["nemotron-3-nano:4b", "qwen2.5-coder:7b"])

    def test_texto_usa_gemma(self):
        self.assertEqual(cascata.recomendar_modelos(64, 24, False, "texto"),
                         ["nemotron-3-nano:30b", "gemma3:12b"])

    def test_pc_fraco_fica_so_com_modelo_pequeno(self):
        self.assertEqual(cascata.recomendar_modelos(4, 0, False, "codigo"), ["qwen2.5-coder:1.5b"])

    def test_tipo_do_projeto(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.py", "b.py", "README.md"):
                Path(d, n).write_text("x")
            self.assertEqual(cascata.tipo_do_projeto(Path(d)), "codigo")
            for n in ("c1.md", "c2.md", "c3.md"):
                Path(d, n).write_text("x")
            self.assertEqual(cascata.tipo_do_projeto(Path(d)), "texto")


class TestCascata(unittest.TestCase):
    def test_revisor_nunca_e_quem_acabou_de_fazer(self):
        ordem = cascata.ordem_de_modelos([A, B, C], inicio=1, rodadas=3)
        self.assertEqual([m["id"] for m in ordem], ["b", "c", "a", "b"])
        for antes, depois in zip(ordem, ordem[1:]):
            self.assertNotEqual(antes["id"], depois["id"])

    def test_para_quando_revisor_aprova(self):
        chamadas = []

        def falso(modelo, mensagens):
            chamadas.append(modelo["id"])
            return "versao 1" if len(chamadas) == 1 else "APROVADO"

        r = cascata.cascata("tarefa", [A, B, C], 0, 3, chamar=falso)
        self.assertEqual(chamadas, ["a", "b"])
        self.assertEqual(r["resultado"], "versao 1")
        self.assertTrue(r["aprovado_pelo_ultimo_revisor"])

    def test_revisor_corrige_e_proximo_recebe_correcao(self):
        vistos = []

        def falso(modelo, mensagens):
            vistos.append(mensagens[0]["content"])
            return {"a": "v1", "b": "v2", "c": "APROVADO"}[modelo["id"]]

        r = cascata.cascata("t", [A, B, C], 0, 2, chamar=falso)
        self.assertEqual(r["resultado"], "v2")
        self.assertIn("v2", vistos[-1])

    def test_limite_de_rodadas(self):
        n = []
        cascata.cascata("t", [A, B], 0, 2, chamar=lambda m, msg: n.append(1) or "outra versao")
        self.assertEqual(len(n), 3)  # fazer + 2 revisões


class TestConfig(unittest.TestCase):
    def test_exemplo_valido(self):
        cfg = cascata.carregar_config(cascata.CONFIG_EXEMPLO)
        ativos = [m for m in cfg["modelos"] if m.get("ativo", True)]
        self.assertGreaterEqual(len(ativos), 2)
        for m in cfg["modelos"]:
            self.assertIn(m["provedor"], cascata.PROVEDORES)


if __name__ == "__main__":
    unittest.main()
