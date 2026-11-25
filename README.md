# SDEFIX — OS-Ken port

SDEFIX identifies elephant flows in software-defined Internet exchange points and reroutes them with the Best Alternative Path (BAP) template.

- *SDEFIX — Identifying Elephant Flows in SDN-Based IXP Networks*, IEEE/IFIP NOMS 2016. [Paper](https://doi.org/10.1109/NOMS.2016.7502792)
- *Mitigating Elephant Flows in SDN-Based IXP Networks*, IEEE ISCC 2017. [Paper](https://doi.org/10.1109/ISCC.2017.8024712)

> [!NOTE]
> This post-publication release is part of an ongoing effort to improve the reproducibility and verifiability of my research. I recovered the OpenFlow controller and measurement files from both papers. The original Django/D3 application and traffic scripts were lost.
>
> I used GLM 5.3 and GPT-6.2 Sol to reconstruct and validate the experiments. GPT-6.2 Sol also helped port them to Python 3 and OS-Ken.

This branch runs the reconstructed experiments on Debian 13 using OS-Ken and Open vSwitch. The `main` branch uses the Ryu stack from the paper era. Both branches include the [original data](results/original/), the [recovered controller](archive/recovered-controller.zip), and the [errata](ERRATA.md).

Follow the [port tutorial](RUNBOOK.md) to provision the environment, run the tests, and inspect the generated output. The [experiment index](results/README.md) describes what each runner verifies.

## License

The code is distributed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for the scope of the license and the original measurement files.
