import Foundation

var checker = Checker()
runColorChecks(&checker)
runBrandingChecks(&checker)
runZoneChecks(&checker)
runWorkspaceChecks(&checker)
runRunChecks(&checker)
runResizeChecks(&checker)
runRenameChecks(&checker)
runLsofChecks(&checker)
runHostsChecks(&checker)
runTextTransformChecks(&checker)
runKeyRemapChecks(&checker)
runZoomDrawChecks(&checker)

print("PowerMacCore self-test: \(checker.passed) passed, \(checker.failed) failed")
exit(checker.failed == 0 ? 0 : 1)
