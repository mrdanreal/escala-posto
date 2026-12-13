# ADR-0006: Token do App da Equipe no Fragmento da URL

- **Status:** Aceito (retroativo, introduzido no PR #10)
- **Data:** 2026-12-12
- **Decisores:** Mantenedor

## Contexto
Frentistas precisam ver a escala e dar ciência pelo celular sem criar conta nem senha. O link é enviado pelo gerente (ex.: WhatsApp).

## Decisão
Cada frentista recebe um link `/equipe#...` com token aleatório. O token fica no **fragmento** da URL (após `#`), que o navegador não envia ao servidor nem a proxies, e o `static/crew.js` o repassa no cabeçalho `X-Crew-Token`. O banco guarda apenas o hash SHA-256 do token. O gerente pode regenerar (`POST`) ou revogar (`DELETE`) o link em `/api/stations/{station_id}/crew/{employee_id}/link`.

## Alternativas consideradas
- **Token na query string (`?t=`):** vazaria em logs de acesso e cabeçalho `Referer`.
- **Login com senha ou OTP por SMS:** atrito alto para o público-alvo e custo de SMS.

## Consequências
- (+) Acesso sem atrito, sem o token aparecer em logs do servidor.
- (−) Quem tiver o link acessa a escala daquele frentista: o link deve ser tratado como credencial e revogado em desligamentos.
