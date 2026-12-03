package ingest

// Temporary: the methods of modules that are not ported yet. Each is removed when its module is in.

// AliasKeys is IngestDecisions::aliasKeys (to port).
func (r *Run) AliasKeys(key string) []string { return nil }

// NoteAmbiguous is IngestDecisions::noteAmbiguous (to port).
func (r *Run) NoteAmbiguous(key string, ids []int64) {}

// GiveKeys is IngestDecisions::giveKeys (to port).
func (r *Run) GiveKeys(device, seenAt int64) {}

// HasPortClasses, OwnPortKey, PortClassDevices are IngestDecisions (to port).
func (r *Run) HasPortClasses() bool                                    { return false }
func (r *Run) OwnPortKey(hostid, localPort int64, name string) *string { return nil }
func (r *Run) PortClassDevices(ownKey string) []int64                  { return nil }

// IfType, Status, MergePseudoPort, ConvertLeftoverPseudoPorts are IngestFarPort (to port).
func IfType(ifType, name string) string                        { return "physical" }
func Status(v string) string                                   { return v }
func (r *Run) MergePseudoPort(device, port int64, name string) {}
func (r *Run) ConvertLeftoverPseudoPorts(device int64)         {}

// LinkReporterSelf is IngestLinks::linkReporterSelf (to port).
func (r *Run) LinkReporterSelf(device int64, hostid, label string) {}
