---
slug: rejeicao-nfe-sefaz
title: Nota fiscal rejeitada pela SEFAZ
module: FIS
---
Quando a SEFAZ rejeita uma NF-e, o status da nota fica Rejeitada e o motivo aparece em **Fiscal > Monitor de NF-e**, na coluna Retorno.

## Rejeições mais comuns

- **Rejeição 539 (duplicidade de NF-e):** a numeração já foi usada. Em **Fiscal > Numeração**, confira a sequência da série e inutilize os números pulados.
- **Rejeição 225 (falha no schema XML):** algum campo obrigatório está vazio, em geral o código NCM do produto ou a inscrição estadual do cliente. Corrija o cadastro e transmita de novo.
- **Rejeição 778 (NCM inexistente):** o NCM do produto não existe na tabela vigente. Atualize o cadastro do produto.
- **NX-2210 Certificado digital vencido:** o certificado A1 da filial expirou. Envie o novo certificado em **Configurações > Filiais > Certificado digital**.

## Retransmitir

Depois de corrigir a causa, abra a nota no monitor e clique em **Retransmitir**. Não crie uma nota nova: isso consome outro número e pode gerar a rejeição 539.

## Lentidão na autorização

Se as notas ficam muito tempo Em processamento, verifique a página de status dos serviços: pode haver instabilidade na comunicação com a SEFAZ.
