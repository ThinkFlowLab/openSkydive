enum CaptureFailure { case stream, permission, prompt }

func captureFailure(requireAccess: Bool, permitted: () -> Bool) -> CaptureFailure {
    guard requireAccess else { return .prompt }
    return permitted() ? .stream : .permission
}
