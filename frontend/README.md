# SwarmIt UI

React 19 + TypeScript, Vite, Tailwind CSS, shadcn components and React Flow. It reads only the API in
`code/src/swarm/app.py`; the guide is [`docs/UI_GUIDE.md`](../docs/UI_GUIDE.md).

```bash
npm install
npm run dev      # dev server; point it at the API with CORS_ORIGINS
npm run build    # writes frontend/dist, which the API serves at /
```
