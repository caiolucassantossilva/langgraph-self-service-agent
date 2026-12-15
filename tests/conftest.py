import os

# Usa a tabela de preços do pacote, para os testes não dependerem de rede.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
