<?php

/**
 * POST topology.ports.bind {id, if_index} or {id, name} (2.99: an interface found by name) — bind a manual port to an interface of the host of its Device (topology-1-model.md §9.7 "Bind to interface"). Takes the run lock (FR-C O-14);
 * the refusals come back as a message for the operator.
 */
class CControllerTopologyPortsBind extends CController {
	use CTopologyJsonInput;

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		$ret = $this->validateJsonInput(['id' => 'required|id', 'if_index' => 'int32', 'name' => 'string']);

		// the index or the name (2.99): one of them is needed
		if ($ret && !$this->hasInput('if_index') && !$this->hasInput('name')) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['title' => _('Invalid request'), 'messages' => [_('The request has missing or malformed parameters.')]]])]));
			$ret = false;
		}

		return $ret;
	}

	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	/** The answer of the page after a bind: the index and the interface of the Port as stored. */
	private static function bound(string $id, array $updated): array {
		$attrs = json_decode((string) (DBfetch(DBselect('SELECT attrs FROM topo_nodes WHERE id='.zbx_dbstr($id)), false)['attrs'] ?? '{}'), true) ?: [];
		$pseudo = !empty($attrs['pseudo']) && ($attrs['source'] ?? null) !== 'manual';
		$index = $attrs[$pseudo ? 'bind_if_index' : 'if_index'] ?? null;

		return ['if_index' => $index === null ? null : (int) $index, 'interface' => $attrs['interface_name'] ?? null];
	}

	protected function doAction() {
		try {
			// task 232 (API §6.2): the page writes through `topologyport.update`, as the API client does: one permission check, one audit record, the run lock of the method; the texts are those of the domain code
			$binding = $this->hasInput('if_index') ? ['if_index' => (int) $this->getInput('if_index')] : ['name' => (string) $this->getInput('name')];
			$updated = API::TopologyPort()->update([['portid' => $this->getInput('id'), 'binding' => $binding]]);

			if ($updated === false) {
				throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
			}

			$result = ['id' => $this->getInput('id')] + self::bound((string) $this->getInput('id'), $updated);

			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['success' => true] + $result)]));
		}
		catch (Exception $exception) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode(['error' => ['messages' => [$exception->getMessage()]]])]));
		}
	}
}
