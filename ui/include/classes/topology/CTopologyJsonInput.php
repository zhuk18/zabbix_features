<?php

/**
 * Input validation of the topology JSON endpoints: a refused request answers in JSON like every other refusal of these endpoints (access denied,
 * a wrong CSRF token: {"error": {"title", "messages"}}), never with a redirect to an HTML page.
 */
trait CTopologyJsonInput {

	protected function validateJsonInput(array $rules): bool {
		if ($this->validateInput($rules)) {
			return true;
		}

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode([
			'error' => ['title' => _('Invalid request'), 'messages' => [_('The request has missing or malformed parameters.')]]
		])]));

		return false;
	}

	/** Task 234: the result of a method of the API called by a controller; a refusal (the method gives false and the messages) is an exception with the text of the method, which the controller shows as it is. */
	protected static function apiResult($result) {
		if ($result === false) {
			throw new Exception(implode(' ', array_column(get_and_clear_messages(), 'message')));
		}

		return $result;
	}
}
