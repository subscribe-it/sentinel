# Admin panel (Angular)

Generate the app here (standalone components, SCSS, routing):

```bash
npx @angular/cli@latest new panel-angular --directory . --style=scss --routing --ssr=false
```

Auth: OIDC code flow + PKCE against Keycloak (e.g. `angular-auth-oidc-client`).
Screens (stage 1): sites, domain verification, scan reports, uptime, notification channels.
