<?php declare(strict_types = 0);
/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/


/**
 * Create or update a topology prototype (task 210) from its modal window (task 221): the API does the validation; a failure is shown in the window, which keeps the input.
 */
class CControllerTopologyPrototypeSave extends CController {

	protected function init(): void {
		$this->setPostContentType(self::POST_CONTENT_TYPE_JSON);
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'context' =>				'required|in '.implode(',', ['host', 'template']),
			'parent_discoveryid' =>		'required|db items.itemid',
			'topology_prototypeid' =>	'db topology_prototype.topology_prototypeid',
			'discover' =>				'in '.implode(',', [CTopologyRulePrototype::DISCOVER, CTopologyRulePrototype::NO_DISCOVER]),
			'description' =>			'db topology_prototype.description',
			'sections' =>				'array'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
				'error' => [
					'messages' => array_column(get_and_clear_messages(), 'message')
				]
			])]));
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		return $this->getInput('context') === 'host'
			? $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)
			: $this->checkAccess(CRoleHelper::UI_CONFIGURATION_TEMPLATES);
	}

	protected function doAction(): void {
		$sections = [];

		// the window sends the inputs of a block only while its box is ticked
		foreach ($this->getInput('sections', []) as $section => $input) {
			if (!is_array($input) || !array_key_exists('on', $input)) {
				continue;
			}

			$fields = [];

			// D132: an empty input is the default macro (nothing is stored); "Not used" stores ''; a text equal to the default is dropped by the API
			$unused = is_array($input['unused'] ?? null) ? $input['unused'] : [];

			foreach ($input['field'] ?? [] as $name => $value) {
				if (array_key_exists($name, $unused)) {
					$fields[] = ['name' => (string) $name, 'value' => ''];
				}
				elseif (is_string($value) && $value !== '') {
					$fields[] = ['name' => (string) $name, 'value' => $value];
				}
			}

			foreach (array_diff_key($unused, $input['field'] ?? []) as $name => $_) {
				$fields[] = ['name' => (string) $name, 'value' => ''];
			}

			$source = CTopologyRulePrototype::SOURCE_MACRO;
			$source_macro = '';

			if ($section == ZBX_TOPOLOGY_SECTION_NEIGHBOR) {
				$source = (int) ($input['source'] ?? CTopologyRulePrototype::SOURCE_MACRO);

				if ($source == CTopologyRulePrototype::SOURCE_MACRO) {
					$source_macro = trim($input['source_macro'] ?? '');
				}
			}

			$sections[] = [
				'section' => (int) $section,
				'source' => $source,
				'source_macro' => $source_macro,
				'name_template' => trim($input['name_template'] ?? ''),
				'key_template' => trim($input['key_template'] ?? ''),
				'fields' => $fields
			];
		}

		// the window sends the box "Discover" only when it is ticked
		$tp = ['sections' => $sections, 'discover' => (int) $this->getInput('discover', CTopologyRulePrototype::NO_DISCOVER),
			'description' => $this->getInput('description', '')
		];

		// of an inherited prototype only "discover" is changed: the window sends no other input of it, and the API refuses any other property
		if ($this->hasInput('topology_prototypeid') && API::TopologyPrototype()->get([
			'output' => [],
			'topology_prototypeids' => $this->getInput('topology_prototypeid'),
			'inherited' => true
		])) {
			$tp = ['discover' => $tp['discover']];
		}

		if ($this->hasInput('topology_prototypeid')) {
			$tp['topology_prototypeid'] = $this->getInput('topology_prototypeid');
			$result = API::TopologyPrototype()->update([$tp]);
			$ok = _('Topology prototype updated');
			$fail = _('Cannot update topology prototype');
		}
		else {
			$tp['itemid'] = $this->getInput('parent_discoveryid');
			$result = API::TopologyPrototype()->create([$tp]);
			$ok = _('Topology prototype created');
			$fail = _('Cannot create topology prototype');
		}

		if ($result) {
			$output = ['success' => ['title' => $ok]];

			if ($messages = get_and_clear_messages()) {
				$output['success']['messages'] = array_column($messages, 'message');
			}
		}
		else {
			$output = ['error' => ['title' => $fail, 'messages' => array_column(get_and_clear_messages(), 'message')]];
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($output)]));
	}
}
