# Applicant screens

The `deriveScreen` function is the only route from a `SessionStatusResponse` to
an applicant screen. Unknown enum values show the safe wait/help screen.

| API state / action                                                                                           | Screen                                    | Message keys                                                          |
| ------------------------------------------------------------------------------------------------------------ | ----------------------------------------- | --------------------------------------------------------------------- |
| `current_step=consent`                                                                                       | Privacy notice, version, accept/decline   | `consentTitle`, `welcome`, `version`, `accept`, `decline`             |
| `current_step=personal_info`                                                                                 | Personal details form                     | `personalTitle`, `fullName`, `dob`, `address`, `nationalId`, `gender` |
| `current_step=id_verification`                                                                               | Rear camera / file selection              | `idTitle`, `idBody`, `capture`, `chooseFile`, `upload`                |
| `required_action=UPLOAD_NEW_ID_IMAGE`                                                                        | New ID image                              | `idRetryTitle`, `attempts`                                            |
| `required_action=CORRECT_PERSONAL_DATA`                                                                      | Correction form with returned field names | `correctionTitle`, field labels                                       |
| `current_step=id_verification_in_progress`, `biometric_verification_in_progress`, `verification_in_progress` | Generic processing                        | `processingTitle`, `stepId`, `stepFace`, `stepFinal`                  |
| `current_step=selfie_capture` / `required_action=START_BIOMETRIC`                                            | Biometric start and front camera          | `selfieTitle`, `inst_*`, `capture`                                    |
| `required_action=CAPTURE_NEW_SELFIE`                                                                         | New selfie capture                        | `selfieRetryTitle`, `attempts`                                        |
| `verification_outcome=VERIFIED`                                                                              | Complete                                  | `verifiedTitle`, `verifiedBody`, `returnBank`                         |
| `verification_outcome=VERIFICATION_REJECTED`                                                                 | Generic unsuccessful                      | `rejectedTitle`, `rejectedBody`, `returnBank`                         |
| `verification_outcome=PENDING_REVIEW` or pending case                                                        | Review pending                            | `reviewTitle`, `reviewBody`, `returnBank`                             |
| cancelled / expired session                                                                                  | Cancelled / expired                       | `cancelledTitle` or `expiredTitle`, return action when supplied       |
| unrecognized state                                                                                           | Safe wait/help                            | `unknownTitle`, `contactBank`                                         |

All visible strings are in `messages/ar.json` and `messages/en.json`. Stable
error and required-action copy is catalogued in [`ERROR_CODES.md`](./ERROR_CODES.md). The
consent notice itself is fetched from the API in the selected language. Error
codes are mapped centrally to generic localization keys; provider/internal
failure arrays are never rendered.
