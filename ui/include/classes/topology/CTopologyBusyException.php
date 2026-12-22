<?php declare(strict_types = 0);

/** The run holds the lock for longer than a write waits for it (model §6.1, FR-C O-14): the message is the text of the model, CTopologyRunRules::BUSY_MESSAGE. */
class CTopologyBusyException extends Exception {

	public function __construct(string $message = CTopologyRunRules::BUSY_MESSAGE) {
		parent::__construct($message);
	}
}
