<?php

/**
 * "Convert to device" on a Junction (FR-0 Later 18, D146, UI §12.6): one operator step that makes what the manual path of release 1 makes by hand: a manual Device (class switch) with
 * one manual Port for each anchor Port of the Junction, a manual link from each anchor Port to its Port of the new Device, and "Keep manual" on each link for each Device that the
 * reporter saw behind the Port (the hidden neighbors of the new link). The calls are the API methods of the page (topologydevice.create, topologyport.get, topologylink.create, topologylink.keep); an error undoes the calls before it.
 */
class CTopologyJunctionConvert {

	private const DEVICE_CLASS_SWITCH = 2;

	/**
	 * @param string $name   the name of the new Device
	 * @param array  $parts  [{port_id, device_ids: []}, ...]: the anchor Ports of the Junction with the Devices seen behind each
	 *
	 * @return array  {device_id, links: [{port_id, link_id}]}
	 * @throws Exception
	 */
	public function convert(string $name, array $parts): array {
		$name = trim($name);

		if ($name === '') {
			throw new Exception(_('The name is empty.'));
		}

		if (!$parts) {
			throw new Exception(_('The Junction has no anchor port.'));
		}

		foreach ($parts as $part) {
			if (!is_array($part) || !isset($part['port_id']) || !ctype_digit((string) $part['port_id']) || !is_array($part['device_ids'] ?? null) || !$part['device_ids']) {
				throw new Exception(_('The Junction is not valid.'));
			}

			foreach ($part['device_ids'] as $id) {
				if (!ctype_digit((string) $id)) {
					throw new Exception(_('The Junction is not valid.'));
				}
			}
		}

		$device_id = null;
		$links = [];

		try {
			$ports = [];

			foreach ($parts as $i => $part) {
				$ports[] = ['name' => 'port '.($i + 1)];
			}

			$created = self::result(API::TopologyDevice()->create([['sysname' => $name, 'device_class' => self::DEVICE_CLASS_SWITCH, 'ports' => $ports]]));
			$device_id = (string) $created['deviceids'][0];

			$own = self::result(API::TopologyPort()->get(['deviceids' => [$device_id], 'output' => 'extend']));
			usort($own, static fn (array $a, array $b): int => strnatcmp((string) $a['name'], (string) $b['name']));

			if (count($own) !== count($parts)) {
				throw new Exception(_('The Ports of the new Device were not created.'));
			}

			foreach ($parts as $i => $part) {
				$link = self::result(API::TopologyLink()->create([['src_portid' => (string) $part['port_id'], 'dst_portid' => (string) $own[$i]['portid']]]));
				$link_id = (string) $link['linkids'][0];
				$links[] = ['port_id' => (string) $part['port_id'], 'link_id' => $link_id];

				// the Devices that the new link hides now: the neighbors that the reporter showed on this Port (the page's list is only what it drew)
				$hidden = CTopologyPrototype::hiddenNeighborIds($link_id);

				if ($hidden) {
					self::result(API::TopologyLink()->keep(['linkid' => $link_id, 'deviceids' => $hidden]));
				}
			}
		}
		catch (Exception $exception) {
			$this->undo($device_id, array_column($links, 'link_id'));

			throw $exception;
		}

		return ['device_id' => $device_id, 'links' => $links];
	}

	/** The links first (a Device with a manual link is not deleted), then the Device with its Ports. A failure of the undo is not shown over the first error. */
	private function undo(?string $device_id, array $link_ids): void {
		try {
			if ($link_ids) {
				API::TopologyLink()->delete(array_values($link_ids));
			}

			if ($device_id !== null) {
				API::TopologyDevice()->delete([$device_id]);
			}
		}
		catch (Throwable $exception) {
		}
	}

	private static function result($result) {
		if ($result === false) {
			throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
		}

		return $result;
	}
}
