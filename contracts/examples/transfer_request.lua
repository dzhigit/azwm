-- AltynGroup Lua Contract v0.1
-- Required entrypoint: execute(input)
-- Validates the structure of a transfer request only.
-- It does not verify blockchain addresses or move funds.

function execute(input)
    if type(input) ~= "table" then
        return { valid = false, error = "input_must_be_object" }
    end

    local from = input.from
    local to = input.to
    local amount = input.amount

    if type(from) ~= "string" or from:match("^%s*$") then
        return { valid = false, error = "from_must_be_non_empty_string" }
    end

    if type(to) ~= "string" or to:match("^%s*$") then
        return { valid = false, error = "to_must_be_non_empty_string" }
    end

    if from == to then
        return { valid = false, error = "from_and_to_must_differ" }
    end

    if type(amount) ~= "number"
        or amount <= 0
        or amount ~= amount
        or amount == math.huge
        or amount == -math.huge then
        return { valid = false, error = "amount_must_be_positive_finite_number" }
    end

    return {
        valid = true,
        from = from,
        to = to,
        amount = amount,
        status = "ready_for_transfer"
    }
end
