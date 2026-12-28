precondition(captureFailure(requireAccess: true, permitted: { true }) == .stream)
precondition(captureFailure(requireAccess: true, permitted: { false }) == .permission)
precondition(captureFailure(requireAccess: false) {
    fatalError("Interactive requests do not preflight access")
} == .prompt)
