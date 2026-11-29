# Feature matrix for `/technical-writing`

**Purpose.** This file maps every rule heading in [`../SKILL.md`](../SKILL.md) (R1 to R18 and G1 to G5) to where it comes from. Each entry gives the profile section it rests on, and a quoted passage from report A, report B, or both. Where no report passage exists, the entry says `profile only`. Another agent can use it to check that a rule is grounded, and to see which behaviors are observed in the engineer's formal writing and which come from the profile's account of spontaneous writing.

**Sources.**
- **Profile** is `Forensic Linguistic Profile.txt` (section numbers are the profile's own).
- **A** is the damper-modeling report, `ascexmpl-CPH.tex`. Only authored, client-specific prose is quoted. Template and assignment text is never used as evidence.
- **B** is `Lab1.tex` from `Lab_1__326.zip`, the pipe-flow lab report.

**Quoting.** Every quotation is verbatim from the source file, so LaTeX markup, `~` and curly apostrophes appear as written. A quotation that contains a spelling error is kept as written, and it is only used where the error itself is the point (G2). The profile quotes the report A sentence beginning "Some unscaled responses may fall outside". It is not in the current `ascexmpl-CPH.tex`, so under R5 it is cited as profile only.

**Status.** The profile is qualitative. Nothing here supports a statistical claim about authorship (G5).

## Argument shape

### R1. Specify progressively and keep the earlier claim visible
- **Profile:** §1, §2 (discourse organization), §6, §11.
  - `specification, interrogation, rejection, and refinement of propositions`
  - `The salient linguistic characteristic is the explicit retention of both the initial and modified propositions.`
  - `Rather than silently replacing the first estimate, you expose the revision process.`
- **A:** `The force and energy matches are now separate comparisons, rather than two sequential scaling steps.`
- **A:** `That baseline is not the unscaled set.`
- **B:** `The ratio of this sensor location to the pipe radius is subsequently applied to prescribe sensor placement for 3-, 4-, and 6-inch pipes.`

### R2. Build hypotheses through boundary conditions
- **Profile:** §6 (hypothesis formulation through boundary conditions).
  - `If I have a small model, say like a 4 gigabyte model, can I fit four of them on a 16 gigabyte card? Or more realistically, three of them on a 16 gigabyte card?`
  - `Identify an unstated practical constraint`
  - `Revise the hypothetical within the same turn`
- **A:** `The analysis starts with constrained forcing, cyclic forcing excitations, as opposed to random excitation due to the simplicity of this forcing function.`
- **B:** `Its main weakness is that it strictly requires evenly spaced sample points, which poses no issue in the current analysis as engineers can dictate the step size`

### R3. Accrete clauses, then cut short
- **Profile:** §3.1, §3.2.
  - `I'm trying to get a resin which can cure at slightly above, if not at room temperature or standard temperature, while being able to sustain temperatures over 200 C when cured.`
  - `The interrupting phrase "if not at room temperature" functions as an online qualification.`
  - `Alternation between long, loosely integrated sentences and elliptical fragments`
- **A (long):** `By allowing a broad range of damping behaviors to be investigated within a common numerical framework, including those which are not physically advisable or feasible, response characteristics may be identified and compared across numerical and empirical models.`
- **A (short):** `The prescribed velocity is not the solved response.`
- **B (long):** `The velocity profile model (Eqn.~\ref{eq:v_profile}) assumes ideal flow conditions and does not account for turbulence, pipe roughness, or localized disturbances.`
- **B (short):** `This resolved the need for a home grown rootfinding method.`

### R4. Let epistemic stance follow the speech act
- **Profile:** §4.3.
  - `This is not evidence of inconsistent certainty. Rather, the two types of utterance frequently perform different functions.`
  - `Epistemic stance varies systematically with communicative function`
- **A (hedged):** `These differences suggest that progressive damping may be appealing in applications limiting high-velocity suspension movement, while digressive damping may provide greater resistance at low velocities.`
- **A (categorical):** `One tolerance and one initial step do not establish stability or convergence for either damping law.`
- **B (hedged):** `These simplifications may introduce systematic error into the calculated flow rates.`
- **B (categorical):** `Numerical computations inherently contain round-off errors due to finite precision arithmetic.`

### R5. Use contrast to carry the distinction
- **Profile:** §2 (contrastive constructions), §3.3, §7.
  - `Repeated distinctions of X rather than Y, or X under condition Y`
  - `Some unscaled responses may fall outside physically practical damper travel, but they remain useful for identifying how each mathematical law behaves under a shared excitation.` (profile only for this sentence; see Quoting above)
- **A (rather than):** `These assumptions limit the model to the physical relationships described in the source papers, keeping the study focus on modeling and comparing their described damping behaviors, rather than perfectly modeling a real-world damper.`
- **A (under condition):** `The model produces passive, progressive behavior when $C_1\geq 0$ and $C_2>0$.`
- **B (concessive):** `While Romberg integration is highly accurate, it relies on iterative trapezoidal approximations, introducing truncation error.`

### R6. Restrict the method and the claim
- **Profile:** §4.1.
  - `The desired operation is defined partly by excluding competing operations.`
  - `precision and recurrence of constraints on the response-generating procedure`
- **A:** `The present project does not attempt to establish these relationships or integrate Nair's empirical expression into the governing equation of motion.`
- **A:** `This check does not establish convergence of every response quantity, including transmitted force.`
- **B:** `In this section, the results are presented with no interpretation, to represent the findings impartially.`
- **B:** `Both alternative methods were ultimately not selected due to the additional complexity of derivative calculations.`

### R7. Pair exact terms with restrained colloquial evaluation
- **Profile:** §5.1, §7.
  - `with formal terminology introduced only when necessary to discriminate between competing concepts.`
  - `perfect mix`
  - `home grown rootfinding method`
- **A:** `physics breaking responses`
- **A:** `bottom out the damper body`
- **B:** `bisection is the perfect mix of simplicity and accuracy for this root finding application`
- **B:** `This resolved the need for a home grown rootfinding method.`

### R8. Prefer propositional precision to polish
- **Profile:** §11.
  - `the preservation of distinctions between assumptions, mechanisms, conditions, and requested operations`
  - `a reader may perceive a sentence as casually or incompletely formulated, yet encounter exacting restrictions when attempting to paraphrase its intended meaning.`
- **A:** `The configured runs are 12. The distinct coefficient sets are eight.`
- **A:** `but does not produce equal prescribed-cycle work.`
- **B:** `Increasing the number of integration steps to improve accuracy can inadvertently amplify these minor errors, though their impact is typically minimal.`

### R9. Refer back by name or by the same, not by drift
- **Profile:** §5.2 (deictic compression), limited by G1.
  - `This, that, these, those, here, where, the same, the other, and the last.`
  - `context-dependent referential economy`
- **A:** `The same state equations are used for the Lang and Terenzi cases by changing only the damping-force function $F_d$.`
- **A:** `Here, the damping-force function $F_d$ is exchanged between models while the remaining model parameters and initial conditions are held constant.`
- **B:** `Table~\ref{tab:MultiDiameterResults} lists the flow rate \(Q\) and the sensor location \(r_{v_{\text{ave}}}\) for pipes with diameters of 3, 4, 6, and 8 inches.`

## Report structure

### R10. Frame the problem and objectives first
- **Profile:** §7 (interpretation, indirect support only).
  - `consistent with your broader tendency toward objective-based, constraint-sensitive technical argumentation.`
- **A:** `Colorado State University is looking for a reusable numerical framework to test progressive and digressive damping models.`
- **B:** `An engineer is tasked with identifying the best location for a flow rate sensor within a round pipe.`
- **B:** `The following must be achieved in order to present a sound solution to the problem.`

### R11. Justify the method against the alternatives considered
- **Profile:** §7 (`Lab1.tex`).
  - `Romberg Integration was selected for numerical integration due to its combination of high accuracy and computational efficiency.`
  - `method identification followed by an efficiency-based justification.`
- **A:** `The embedded Cash--Karp RK45 method is selected to estimate local error and adjust the step size as the nonlinear damping response changes`
- **B:** `was selected for numerical integration due to its combination of high accuracy and computational efficiency.`
- **B:** `Weakness: Requires derivative calculations and good initial estimates; sensitive to poor initial guesses or non-differentiable points.`

### R12. Define symbols after the equation
- **Profile:** §7 (indirect).
  - `sequential explanations of equations and numerical methods.`
- **A:** `Here, $t_n$ is the current time, $h$ is the trial step size, and $f$ represents the state equations.`
- **A:** `where $S_f$ is the safety factor.`
- **B:** `where the variables are defined as above and \(C\) is a velocity constant determined experimentally.`

### R13. Keep results separate from interpretation
- **Profile:** §7 (indirect).
  - `conventional scientific exposition`
- **A:** `The normalization basis, response-output procedure, and shared numerical solver are interpreted here.`
- **A:** `These values are not energy dissipation measured from the solved motion.`
- **B:** `In this section, the results are presented with no interpretation, to represent the findings impartially.`
- **B:** `This section interprets the results and sensitivity analysis reported in section ~\ref{subsec:Results}.`

### R14. Quantify verification and sensitivity
- **Profile:** §6 (the damper-modeling discussion).
  - `an initial comparison objective is reconsidered in terms of normalization, sensitivity analysis, numerical behavior, and physically meaningful testing conditions.`
- **A:** `The percentage difference in force transmissibility relative to the tightest-tolerance result will be calculated.`
- **A:** `A run that misses the 2\% turning-point or period-change gate is not plotted, and the cell stops.`
- **B:** `This variation of C resulted in less than 0.1\% variation in sensor position, confirming a robust sensor placement.`
- **B:** `the difference of less than \(0.05\%\) validates the accuracy of the Romberg integration routine`

### R15. Name the sources of error and the limitations, one by one
- **Profile:** §7 (interpretation, indirect support only): `constraint-sensitive technical argumentation`.
- **A:** `The current RK45 controller uses one scalar error scale for displacement and velocity and has no explicit zero-error safeguard or step-size bounds.`
- **A:** `The saved execution records a \texttt{RuntimeWarning} for division by zero in \texttt{step\_size\_control}, at the line that divides by the present error estimate.`
- **B:** `Several sources of error and limitations are acknowledged in this analysis, each affecting the reliability and precision of the results:`
- **B:** `Numerical computations inherently contain round-off errors due to finite precision arithmetic.`

### R16. Tie each recommendation to a result
- **Profile:** §7 (interpretation, indirect support only): `objective-based, constraint-sensitive technical argumentation`.
- **A:** `A sensitivity study is still needed to quantify how variations in the physical parameters and damping coefficients affect the primary response metrics and whether the conclusions remain robust.`
- **B:** `Place Velocity sensor at \(0.7447\,R\).`
- **B:** `For pipes with similar flow profiles, it is advised to position the velocity sensor at approximately \(0.7447\,R\).`
- Report A's own Recommendations section contains only assignment text, so nothing else from it is used.

### R17. Let conclusions return to the stated objectives
- **Profile:** §7 (interpretation, indirect support only): `objective-based`.
- **A:** `The present results do not yet establish that the framework is sufficiently validated for a client decision.`
- **B:** `The custom Romberg integration procedure was successfully applied to compute the flow rate \(Q\) and determine the sensor location \(r_{v_{\text{ave}}}\) for pipes of various diameters.`
- **B:** `Assess robustness of sensor placement to variations in model constant \(C\).`

### R18. Say what the run does not yet show
- **Profile:** §9, §10 (the profile states its own limits in this form).
  - `At present, no empirically calibrated likelihood ratio, error rate, or authorship probability can be assigned.`
  - `The second asserts a discrepancy between an existing representation and an expected one.`
- **A:** `The saved cells stop at that reference case.`
- **A:** `Objective 3 therefore has no accuracy result yet.`
- **A:** `It does not print step counts, turning-point percentages, or response amplitudes, so those quantities are not reported here.`

## Guards

### G1. Do not reproduce the chat artifacts
- **Profile:** §3.2, §4.1, §5.2.
  - `In iOS`
  - `Correct the last line, why don't you, while you're at it?`
  - `This is not what I asked for.`
- **A and B:** profile only. Neither report contains these constructions in authored prose.

### G2. Correct spelling, grammar, capitalization, and punctuation
- **Profile:** §5.3, §2 (orthography).
  - `The combined observations support a description of intermittently unedited orthographic production, but not a well-established personal error system.`
- **B (errors as written, not to be copied):** `ultimatly`, `complecity`, `predicable`
- **A (error as written, not to be copied):** `emperical`

### G3. Exclude template and placeholder text
- **Profile:** §7.
  - `The report also includes residual instructional template text, revised sections, and evidence of substantial editorial intervention.`
- **A (template text, never evidence of style):** `Keep this text here:`
- **A:** `FOR YOUR CONSIDERATION:`
- **A:** `You must provide specific, actionable recommendations for your client.`

### G4. Treat topic vocabulary as subject matter
- **Profile:** introduction and §8.
  - `The central distinction is between your linguistic fingerprint and your technical subject matter.` (bold in the profile)
  - `Technical training and task`
- **A and B:** see the topic-dependent terms below.

### G5. Do not claim the profile identifies the author
- **Profile:** §1, §10, §11.
  - `Whether their combined frequency distinguishes you statistically from comparable technical writers has not yet been established.`
  - `A coherent qualitative stylistic profile is supported. A validated individualizing signature, measured authorship similarity, or defensible attribution likelihood is not yet established.`
- **A and B:** profile only.

## Unslop decisions, with evidence

The rule numbers are those in the `unslop` skill. Rules not listed below conflict with nothing in the profile and were kept as stated in `SKILL.md`.

- **13 (no dashes, no parentheses): dropped.**
  - **Profile:** §2 (punctuation): `Variable segmentation, commas, slash constructions, parentheses, and occasional underpunctuation`
  - **A:** `(the forcing function will not overextend or bottom out the damper body)`
- **24 (one hedge at most): dropped.**
  - **Profile:** §4.3: `Exploratory hedging followed by localized categorical assertions`
  - **A:** `These differences suggest that progressive damping may be appealing in applications limiting high-velocity suspension movement, while digressive damping may provide greater resistance at low velocities.`
- **28 (one idea per sentence): dropped.**
  - **Profile:** §3.1: `conceptual requirements are introduced sequentially rather than rearranged into a maximally economical written structure.`
  - **A:** `By allowing a broad range of damping behaviors to be investigated within a common numerical framework, including those which are not physically advisable or feasible, response characteristics may be identified and compared across numerical and empirical models.`
- **29 (active voice): dropped.**
  - **Profile:** §7: `The text predominantly uses passive or impersonal declarative constructions`
  - **B:** `Romberg integration was selected because it efficiently evaluates finite integrals by refining the trapezoidal rule and only requires a few iterations.`
- **9 (no "not just X, but Y"): kept narrowly.**
  - **Profile:** §3.3: `Syntactically, this often appears through adversative conjunctions, exclusionary constructions, reformulations, or qualification by a counterexample.`
  - **A:** `Instead, the study focuses on establishing a common numerical framework for comparing the progressive and digressive damping models presented by Lang et al.`
- **32 (no metaphor): kept narrowly.**
  - **Profile:** §5.1: `Technical concepts are often expressed using colloquial framing`
  - **B:** `bisection is the perfect mix of simplicity and accuracy for this root finding application`
- **17 (heading case) and 19 (quote style): neutral.** A uses `Overview of the problem` and B uses `Math Model`, so the reports themselves differ.

## Topic-dependent terms (not style rules)

These are the subject matter of the two reports and of the profile's examples. An agent must not add them to a document because the style asks for them, and must not treat their density as a feature.

- **Numerical-method vocabulary:** Romberg integration, Richardson extrapolation, trapezoidal rule, Gauss quadrature, Simpson's rule, bisection, Newton-Raphson, secant method, Cash-Karp, RK45, step size, local error tolerance, truncation error, round-off error, convergence, root-finding.
- **Physical-model vocabulary:** pipe flow, velocity profile, flow rate, sensor placement, damping, progressive and digressive damping, transmissibility, force-velocity curve, critical damping, free decay, normalization (force-matched, energy-matched, baseline), load path.
- **Report-method names:** sensitivity analysis, program verification, and the symbols and numbers in the quotations (Q, `r_{v_{ave}}`, 0.7447, the 0.05% and 0.1% thresholds, 12 runs, and the like). The behavior of quantifying a check is a rule (R14), and the quantities are not.
- **Colloquial items from the profile:** whip up, sweet spot, wildly different, nitpicking, home grown, and perfect mix. R7 asks for the behavior of restrained evaluation, and these phrases are examples of it. Do not turn any of them into a catchphrase.
- **Spontaneous-chat items from the profile:** resin cure temperature, gigabyte model sizes, gear ratios, and iOS fragments. These illustrate R2, R3, and G1, and they do not belong in a report.
