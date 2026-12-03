# Research references

## Primary literature

- Pierre Pfeuty, “The one-dimensional Ising model with a transverse field,” *Annals of Physics* **57**, 79–90 (1970). Exact theory for the transverse-field chain motivates the small dense-matrix benchmark. The protocol specifies its own boundary and Pauli conventions. [DOI](https://doi.org/10.1016/0003-4916(70)90270-8)
- Alberto Peruzzo et al., “A variational eigenvalue solver on a photonic quantum processor,” *Nature Communications* **5**, 4213 (2014). Provides the variational hybrid context for fixed-point evaluation of a locally optimized state. [DOI](https://doi.org/10.1038/ncomms5213)
- Géza Tóth and Otfried Gühne, “Detecting Genuine Multipartite Entanglement with Two Local Measurements,” *Physical Review Letters* **94**, 060501 (2005). Motivates the Bell and GHZ two-setting witness. [DOI](https://doi.org/10.1103/PhysRevLett.94.060501)
- Kristan Temme, Sergey Bravyi, and Jay M. Gambetta, “Error Mitigation for Short-Depth Quantum Circuits,” *Physical Review Letters* **119**, 180509 (2017). Gives the perturbative basis for zero-noise extrapolation. [DOI](https://doi.org/10.1103/PhysRevLett.119.180509)
- Ewout van den Berg, Zlatko K. Minev, and Kristan Temme, “Model-free readout-error mitigation for quantum expectation values,” *Physical Review A* **105**, 032620 (2022). Explains readout randomization, calibration and sampling cost for TREX. [DOI](https://doi.org/10.1103/PhysRevA.105.032620)
- Joel J. Wallman and Joseph Emerson, “Noise tailoring for scalable quantum computation via randomized compiling,” *Physical Review A* **94**, 052325 (2016). Motivates randomized compiling and the separate gate-twirling arm. [DOI](https://doi.org/10.1103/PhysRevA.94.052325)
- Dave Wecker, Matthew B. Hastings, and Matthias Troyer, “Towards Practical Quantum Variational Algorithms,” *Physical Review A* **92**, 042303 (2015). Motivates the proposed Hamiltonian-inspired circuit. [Author preprint](https://arxiv.org/abs/1507.08969)

## Implementation guidance

IBM's Estimator tutorial illustrates how mitigation options compose. The pinned Runtime 0.51 implementation and its local tests govern the available API and behavior here. [IBM mitigation tutorial](https://quantum.cloud.ibm.com/docs/en/tutorials/combine-error-mitigation-techniques) · [Runtime release notes](https://quantum.cloud.ibm.com/docs/en/api/qiskit-ibm-runtime/release-notes) · [Qiskit bit ordering](https://quantum.cloud.ibm.com/docs/en/guides/bit-ordering)

The repository implements its own small controls, compilation sweep, record checks and accounting around these established methods. The experiment code was written for this repository. [Experiment protocol](EXPERIMENT_PROTOCOL.md)
