# Infrastructure (Terraform)

Built in Phases 5–6. Layout and module interface: [LLD section 12](../docs/04-LLD.md#12-terraform).

- `modules/{aws,azure,gcp}/<module>`: same module names, inputs, and outputs on every cloud
- `stacks/{cloud}`: composes the modules for one cloud
- `envs/{dev,staging,prod}`: per-environment `tfvars` and backend config
- `bootstrap/{cloud}`: one-time remote-state resources
