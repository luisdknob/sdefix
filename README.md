# SDEFIX — NOMS 2016 and ISCC 2017 reproduction artifacts

This repository preserves measurement files and a recovered controller from two studies of elephant flows at software-defined Internet exchange points. It also contains reconstructed Mininet experiments for identification and mitigation.

- *SDEFIX — Identifying Elephant Flows in SDN-Based IXP Networks*, IEEE/IFIP NOMS 2016. [Paper](https://doi.org/10.1109/NOMS.2016.7502792)
- *Mitigating Elephant Flows in SDN-Based IXP Networks*, IEEE ISCC 2017. [Paper](https://doi.org/10.1109/ISCC.2017.8024712)

## Release note

> [!NOTE]
> This post-publication release is part of an ongoing effort to improve the reproducibility and verifiability of my research. I recovered the OpenFlow controller and measurement files from both papers. The original Django/D3 application and traffic scripts were lost.
>
> I used GLM 5.3 and GPT-6.2 Sol to reconstruct the sFlow collector, flow identifier, BAP recommendation code, and Mininet experiments. I also used them to review the evidence and validate the reconstructed runs.

The [recovered controller ZIP](archive/recovered-controller.zip) preserves the source bytes. The [runtime copy](code/controller/simple_switch_luis.py) adds an initialization guard for packets that arrive before topology discovery. The controller carries its original [Apache 2.0 license](code/controller/LICENSE). [Checksums](MANIFEST.sha256) cover the archive and original data. The [errata](ERRATA.md) clarify the reported traffic rate and repetition counts.

## Reproduction

The [runbook](RUNBOOK.md) gives the setup, commands, and settings for both papers. The [experiment index](results/README.md) lists what each runner can verify and points to the original data. The [implementation notes](DECISIONS.md) describe the reconstructed setup.

The reconstructed [snapshot viewer](RUNBOOK.md#6-view-a-snapshot) draws the network topology and highlights elephant-flow paths.

The `os-ken` branch provides a Python 3 port for Debian 13 with its own tutorial and validation commands.

## License

The code is distributed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for the scope of the license and the original measurement files.
