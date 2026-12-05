# ViralClip Pilot Runbook

## Objetivo

Ejecutar el primer proyecto piloto desde el alta comercial hasta el cierre económico sin publicar ni cobrar de forma real por error.

## Antes de comenzar

1. Confirma que el servidor responde en `http://127.0.0.1:8000/api/health`.
2. Confirma que la aplicación inició en un único proceso y que no se expuso a otra interfaz.
3. Conserva una copia de `C:\viralclip\Logs\viralclip.db`.
4. Conserva `C:\viralclip\Rights\Evidence`.
5. Conserva `C:\viralclip\Logs\` y `C:\viralclip\Models\` con las configuraciones necesarias.
6. Solicita al cliente los datos comerciales y jurídicos, no uses datos personales sin finalidad operativa.

## Flujo operativo

1. Crea el cliente en `Agency > CRM`.
2. Añade el contacto principal y vincula los creadores existentes de Rights Manager.
3. Solicita al cliente:
   - titular de derechos;
   - representante, si existe;
   - alcance territorial;
   - plataformas;
   - usos comerciales;
   - vigencia;
   - evidencia escrita;
   - autorizaciones de música y material de terceros;
   - consentimiento para gestionar cuentas sociales.
4. Crea el titular y el representante en Rights Manager.
5. Adjunta las evidencias desde la ficha de autorización.
6. Revisa y verifica identidad, facultades y alcance del representante.
7. Crea la autorización completa y envíala a revisión humana.
8. Solo aprueba si existe evidencia aceptada y los permisos son suficientes.
9. Crea una cotización en Agency.
10. Revisa subtotal, descuentos y total recalculados por backend.
11. Acepta la cotización mediante confirmación explícita.
12. Conserva el acuerdo generado y su fotografía de términos.
13. Crea el proyecto, asigna fecha límite, operador y presupuesto.
14. Importa el video original y crea o vincula el job/lote existente.
15. Abre la Sala de corte desde el lote.
16. Revisa candidatos y exporta internamente.
17. Crea el entregable y conserva su clip, asset, grant, versión y hash.
18. Mueve el entregable por revisión interna y revisión del cliente.
19. Registra manualmente la aprobación recibida por correo o canal externo.
20. Verifica nuevamente derechos, plataforma y cuenta destino.
21. Selecciona cuenta del creador o cuenta administrada por la agencia.
22. Publica solamente con autorización, cuenta conectada y confirmación humana.
23. Reconciliada una entrega incierta antes de declarar éxito.
24. Registra pagos parciales o completos sin superar el saldo contratado.
25. Registra gastos asociados al proyecto.
26. Consulta el margen estimado de caja y cierra el proyecto únicamente al confirmar entregas.

## Lista de comprobación

- [ ] Cliente registrado.
- [ ] Creador vinculado.
- [ ] Titular registrado.
- [ ] Evidencias verificadas.
- [ ] Representante comprobado, si aplica.
- [ ] Cotización aceptada.
- [ ] Acuerdo vinculado.
- [ ] Proyecto activo.
- [ ] Video procesado localmente.
- [ ] Entregables creados.
- [ ] Derechos revalidados.
- [ ] Aprobar/rechazar registrado.
- [ ] Cuenta social fijada.
- [ ] Publicación confirmada por plataforma.
- [ ] Pago registrado.
- [ ] Gastos registrados.
- [ ] Resultado estimado revisado.

## Simulación segura

Ejecuta:

```powershell
Invoke-RestMethod -Method Post 'http://127.0.0.1:8000/api/agency/simulation/run'
```

La respuesta usa `TEST-*`, `DEMO` y `mode: SIMULATION`. Nunca activa OAuth ni publicación real.

## Backup y restauración

El respaldo actual de preparación está en:

`C:\viralclip\Logs\viralclip-pilot-backup.sqlite`

Restauración aislada:

1. Detén ViralClip.
2. Conserva `viralclip.db` como copia histórica.
3. Copia el respaldo a una base temporal.
4. Ejecuta `PRAGMA integrity_check`.
5. Solo sustituye la base real después de comprobar la copia.

Archivos que deben respaldarse:

- `Logs\viralclip.db`
- `Logs\viralclip.db-wal`
- `Logs\viralclip.db-shm`, si existe
- `Rights\Evidence\`
- `Models\`
- `app\publishing` se configura mediante los secretos protegidos existentes
